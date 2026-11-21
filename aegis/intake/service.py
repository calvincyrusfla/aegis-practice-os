"""Intake service: prospects and parties, engagement letters, the signing simulator, opening the matter.

Follows docs/intake-rules.md. ``IntakeService`` is used by signed-in users (permissions and ethical walls
are checked). ``SigningService`` is the demo e-signature simulator: the token in the link is the
credential, so it needs no signed-in user (rule 8).

Terms (``Prospect.terms``) are a JSON object with these optional keys: ``scope``, ``hourly_rates``
(list of ``{title, rate}``), ``flat_fee_amount``, ``flat_fee_bill_on``, ``milestones`` (list of
``{description, amount}``), ``contingency_percent``, ``costs_advanced_by_firm``,
``hybrid_monthly_amount``, ``hybrid_included_hours``, ``hybrid_overage_rate``, ``retainer_amount``,
``budget_amount``, ``payment_terms_days``. Amounts are stored as strings so no float is ever used.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypeVar, cast
from uuid import UUID

from sqlalchemy import Engine, exists, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from aegis.audit import with_reason
from aegis.auth.permissions import Permission, require_matter_access
from aegis.branding.documents import document_brand
from aegis.core.firm_time import firm_today
from aegis.errors import AegisError, NotFound, PermissionDenied, from_db_message
from aegis.intake.conflicts import normalize
from aegis.intake.engagement import (
    Arrangement,
    EngagementLetter,
    Milestone,
    RateLine,
    render_engagement_letter,
)
from aegis.intake.outbox import Attachment, record_message
from aegis.models.billing import FLAT_FEE_BILL_ON, MatterBillingTerms, MatterFeeMilestone
from aegis.models.intake import (
    PROSPECT_KIND,
    PROSPECT_PARTY_ROLE,
    ConflictHit,
    ConflictSearch,
    Prospect,
    ProspectParty,
    SignatureRequest,
)
from aegis.models.matters import (
    BILLING_ARRANGEMENT,
    EthicalWall,
    Matter,
    MatterParty,
    MatterTeamMember,
)
from aegis.models.parties import Client, ClientContact, Party
from aegis.models.platform import Firm, User
from aegis.models.portal import SettlementStatement
from aegis.tenancy import firm_session
from aegis.web.session import SessionUser

__all__ = [
    "EngagementSent",
    "IntakeService",
    "OpenedMatter",
    "SigningPage",
    "SigningService",
]

T = TypeVar("T")

EDITABLE_STATUSES = ("DRAFT", "CONFLICT_CHECK", "CLEARED", "WAIVED")
MIN_TOKEN_LENGTH = 32

_FIELD_LIMITS: dict[str, int] = {
    "name": 200,
    "contact_name": 200,
    "phone": 40,
    "address_line1": 200,
    "address_line2": 200,
    "city": 100,
    "region": 100,
    "postal_code": 20,
    "practice_area": 60,
    "matter_title": 200,
}
_TEXT_FIELDS = tuple(_FIELD_LIMITS) + ("email", "country")
_EDITABLE_FIELDS = frozenset(
    {"kind", "aliases", "responsible_attorney_id", "billing_arrangement", "terms", *_TEXT_FIELDS}
)
_AMOUNT_TERMS = (
    "flat_fee_amount",
    "hybrid_monthly_amount",
    "hybrid_included_hours",
    "hybrid_overage_rate",
    "retainer_amount",
    "budget_amount",
)
_TERM_KEYS = frozenset(
    {
        "scope",
        "hourly_rates",
        "flat_fee_bill_on",
        "milestones",
        "contingency_percent",
        "costs_advanced_by_firm",
        "payment_terms_days",
        *_AMOUNT_TERMS,
    }
)
_CLIENT_NUMBER = re.compile(r"^CL-(\d{4})-(\d{4})$")
_MATTER_NUMBER = re.compile(r"^(\d{4})-(\d{4})-(\d{3})$")
_ORGANIZATION_WORD = re.compile(
    r"\b(llc|inc|incorporated|corp|corporation|co|company|ltd|lp|llp|pc|pllc|pa|group|bank|insurance|"
    r"insurers|assurance|associates|partners|trust|holdings)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EngagementSent:
    request_id: UUID
    token: str
    message_id: UUID


@dataclass(frozen=True)
class OpenedMatter:
    matter_id: UUID
    matter_number: str
    client_id: UUID
    client_number: str
    new_client: bool


@dataclass(frozen=True)
class SigningPage:
    """What the local signing page shows."""

    request_id: UUID
    title: str
    firm_name: str
    signer_name: str
    status: str
    can_sign: bool
    document: bytes
    document_sha256: str
    sent_at: datetime
    completed_at: datetime | None
    decline_reason: str | None


def _write(session: Session, reason: str, action: Callable[[], T]) -> T:
    """Run ``action`` and flush inside a savepoint, with the audit reason set.

    Database guard errors become AegisError; the savepoint keeps the transaction usable.
    """
    with with_reason(session, reason):
        try:
            with session.begin_nested():
                result = action()
                session.flush()
        except DBAPIError as exc:
            error = from_db_message(str(exc.orig))
            if error is not None:
                raise error from None
            raise
    return result


def _restored_status(session: Session, prospect_id: UUID) -> str:
    """The status a prospect goes back to when its letter is declined: WAIVED if a waiver was used."""
    latest = session.execute(
        select(ConflictSearch.search_id)
        .where(ConflictSearch.prospect_id == prospect_id)
        .order_by(ConflictSearch.run_at.desc(), ConflictSearch.search_id.desc())
        .limit(1)
    ).scalar_one_or_none()
    if latest is None:
        return "CLEARED"
    waived = session.execute(
        select(exists().where(ConflictHit.search_id == latest, ConflictHit.resolution == "WAIVED"))
    ).scalar_one()
    return "WAIVED" if waived else "CLEARED"


def _amount(value: Any, what: str) -> Decimal:
    try:
        parsed = Decimal(str(value).strip())
    except ArithmeticError:
        raise AegisError("INVALID_TERMS", f"The {what} is not a valid number.") from None
    if not parsed.is_finite() or parsed < 0:
        raise AegisError("INVALID_TERMS", f"The {what} must be zero or more.")
    return parsed


def _clean_terms(terms: Any) -> dict[str, Any]:
    if not isinstance(terms, Mapping):
        raise AegisError("INVALID_TERMS", "The billing terms must be an object.")
    unknown = sorted(set(terms) - _TERM_KEYS)
    if unknown:
        raise AegisError("INVALID_TERMS", f"Unknown billing terms: {', '.join(unknown)}.")
    out: dict[str, Any] = {}
    for key in _AMOUNT_TERMS:
        if terms.get(key) is not None:
            out[key] = str(_amount(terms[key], key.replace("_", " ")))
    if terms.get("contingency_percent") is not None:
        percent = _amount(terms["contingency_percent"], "contingency percent")
        if percent > 100:
            raise AegisError("INVALID_TERMS", "The contingency percent cannot be more than 100.")
        out["contingency_percent"] = str(percent)
    if terms.get("scope") is not None:
        out["scope"] = str(terms["scope"]).strip()
    if terms.get("costs_advanced_by_firm") is not None:
        out["costs_advanced_by_firm"] = bool(terms["costs_advanced_by_firm"])
    if terms.get("payment_terms_days") is not None:
        try:
            days = int(terms["payment_terms_days"])
        except (TypeError, ValueError):
            raise AegisError("INVALID_TERMS", "The payment terms must be a whole number of days.") from None
        if days < 0:
            raise AegisError("INVALID_TERMS", "The payment terms cannot be negative.")
        out["payment_terms_days"] = days
    if terms.get("flat_fee_bill_on") is not None:
        if terms["flat_fee_bill_on"] not in FLAT_FEE_BILL_ON:
            raise AegisError("INVALID_TERMS", f"Bill the flat fee on one of: {', '.join(FLAT_FEE_BILL_ON)}.")
        out["flat_fee_bill_on"] = terms["flat_fee_bill_on"]
    for key, label, number in (("hourly_rates", "title", "rate"), ("milestones", "description", "amount")):
        rows = terms.get(key)
        if rows is None:
            continue
        if not isinstance(rows, Sequence) or isinstance(rows, str):
            raise AegisError("INVALID_TERMS", f"The {key.replace('_', ' ')} must be a list.")
        cleaned: list[dict[str, str]] = []
        for row in rows:
            if not isinstance(row, Mapping) or not str(row.get(label, "")).strip():
                raise AegisError("INVALID_TERMS", f"Each of the {key.replace('_', ' ')} needs a {label}.")
            cleaned.append({label: str(row[label]).strip(), number: str(_amount(row.get(number), number))})
        out[key] = cleaned
    return out


def _decimal_term(terms: Mapping[str, Any], key: str) -> Decimal | None:
    value = terms.get(key)
    return None if value is None else Decimal(str(value))


class IntakeService:
    def __init__(self, session: Session, user: SessionUser) -> None:
        self.session = session
        self.user = user

    # --- helpers ---

    def _need(self, permission: Permission, action: str) -> None:
        if permission not in self.user.permissions:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _need_intake(self, action: str) -> None:
        held = self.user.permissions
        if Permission.open_close_matters not in held and Permission.manage_conflicts not in held:
            raise PermissionDenied(
                "PERMISSION_DENIED",
                f"You don't have permission to {action}. Ask a managing partner to change your role.",
            )

    def _prospect(self, prospect_id: UUID) -> Prospect:
        prospect = self.session.execute(
            select(Prospect).where(Prospect.prospect_id == prospect_id, Prospect.firm_id == self.user.firm_id)
        ).scalar_one_or_none()
        if prospect is None:
            raise NotFound("PROSPECT_NOT_FOUND", "That prospect does not exist. Reload and try again.")
        if prospect.opened_matter_id is not None:
            require_matter_access(self.session, self.user.user_id, prospect.opened_matter_id)
        return prospect

    @staticmethod
    def _editable(prospect: Prospect) -> None:
        if prospect.status not in EDITABLE_STATUSES:
            raise AegisError(
                "PROSPECT_LOCKED",
                f"This prospect is {prospect.status.replace('_', ' ').lower()} and can no longer be edited.",
            )

    @staticmethod
    def _search_again(prospect: Prospect) -> None:
        """A changed intake needs a new conflict search (rule 5)."""
        if prospect.status != "DRAFT":
            prospect.status = "DRAFT"

    def _attorney(self, user_id: UUID) -> User:
        attorney = self.session.execute(
            select(User).where(
                User.user_id == user_id, User.firm_id == self.user.firm_id, User.status == "ACTIVE"
            )
        ).scalar_one_or_none()
        if attorney is None:
            raise AegisError("ATTORNEY_NOT_FOUND", "The responsible attorney is not an active user here.")
        return attorney

    def _clean(self, values: Mapping[str, Any]) -> dict[str, Any]:
        unknown = sorted(set(values) - _EDITABLE_FIELDS)
        if unknown:
            raise AegisError("UNKNOWN_FIELD", f"These fields cannot be set: {', '.join(unknown)}.")
        out: dict[str, Any] = {}
        for key, value in values.items():
            if key == "kind":
                if value not in PROSPECT_KIND:
                    raise AegisError("INVALID_KIND", f"The kind must be one of: {', '.join(PROSPECT_KIND)}.")
                out[key] = value
            elif key == "aliases":
                seen: dict[str, str] = {}
                for alias in value or ():
                    cleaned = str(alias).strip()
                    if cleaned:
                        seen.setdefault(cleaned.casefold(), cleaned)
                out[key] = list(seen.values())
            elif key == "responsible_attorney_id":
                if value is not None:
                    self._attorney(value)
                out[key] = value
            elif key == "billing_arrangement":
                if value is not None and value not in BILLING_ARRANGEMENT:
                    raise AegisError(
                        "INVALID_ARRANGEMENT",
                        f"The billing arrangement must be one of: {', '.join(BILLING_ARRANGEMENT)}.",
                    )
                out[key] = value
            elif key == "terms":
                out[key] = _clean_terms(value)
            else:
                out[key] = self._clean_text(key, value)
        return out

    @staticmethod
    def _clean_text(key: str, value: Any) -> str | None:
        cleaned = None if value is None else str(value).strip() or None
        label = key.replace("_", " ")
        if key == "name" and cleaned is None:
            raise AegisError("NAME_REQUIRED", "The prospect needs a name.")
        if cleaned is not None and len(cleaned) > _FIELD_LIMITS.get(key, 254):
            raise AegisError("VALUE_TOO_LONG", f"The {label} is too long.")
        if key == "email" and cleaned is not None and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", cleaned):
            raise AegisError("INVALID_EMAIL", "The email address is not valid.")
        if key == "country" and cleaned is not None:
            if not re.fullmatch(r"[A-Za-z]{2}", cleaned):
                raise AegisError("INVALID_COUNTRY", "The country must be a two-letter code.")
            cleaned = cleaned.upper()
        return cleaned

    # --- reading ---

    def get_prospect(self, prospect_id: UUID) -> Prospect:
        return self._prospect(prospect_id)

    def list_prospects(self, status: str | None = None) -> list[Prospect]:
        stmt = select(Prospect).where(
            Prospect.firm_id == self.user.firm_id,
            ~exists().where(
                EthicalWall.matter_id == Prospect.opened_matter_id, EthicalWall.user_id == self.user.user_id
            ),
        )
        if status is not None:
            stmt = stmt.where(Prospect.status == status)
        return list(self.session.execute(stmt.order_by(Prospect.created_at.desc())).scalars())

    def parties(self, prospect_id: UUID) -> list[ProspectParty]:
        self._prospect(prospect_id)
        stmt = (
            select(ProspectParty)
            .where(ProspectParty.prospect_id == prospect_id)
            .order_by(ProspectParty.created_at, ProspectParty.prospect_party_id)
        )
        return list(self.session.execute(stmt).scalars())

    # --- prospects and parties ---

    def create_prospect(self, *, kind: str, name: str, **details: Any) -> Prospect:
        self._need_intake("create a prospect")
        clean = self._clean({"kind": kind, "name": name, **details})
        prospect = Prospect(firm_id=self.user.firm_id, created_by=self.user.user_id, status="DRAFT", **clean)

        def action() -> None:
            self.session.add(prospect)

        _write(self.session, "Created prospect", action)
        self.session.refresh(prospect)
        return prospect

    def update_prospect(self, prospect_id: UUID, **changes: Any) -> Prospect:
        self._need_intake("edit a prospect")
        prospect = self._prospect(prospect_id)
        self._editable(prospect)
        clean = self._clean(changes)
        renamed = ("name" in clean and clean["name"] != prospect.name) or (
            "aliases" in clean and clean["aliases"] != list(prospect.aliases or [])
        )

        def action() -> None:
            for key, value in clean.items():
                setattr(prospect, key, value)
            if renamed:
                self._search_again(prospect)

        _write(self.session, "Updated prospect", action)
        self.session.refresh(prospect)
        return prospect

    def add_party(
        self, prospect_id: UUID, *, name: str, role: str, aliases: Sequence[str] = ()
    ) -> ProspectParty:
        self._need_intake("edit a prospect")
        prospect = self._prospect(prospect_id)
        self._editable(prospect)
        cleaned = self._clean_text("name", name)
        assert cleaned is not None
        if role not in PROSPECT_PARTY_ROLE:
            raise AegisError("INVALID_ROLE", f"The role must be one of: {', '.join(PROSPECT_PARTY_ROLE)}.")
        alias_list = self._clean({"aliases": aliases})["aliases"]
        duplicate = self.session.execute(
            select(ProspectParty.prospect_party_id).where(
                ProspectParty.prospect_id == prospect_id,
                func.lower(ProspectParty.name) == cleaned.lower(),
                ProspectParty.role == role,
            )
        ).first()
        if duplicate is not None:
            raise AegisError("PARTY_EXISTS", "That party is already on this intake with the same role.")
        party = ProspectParty(
            firm_id=self.user.firm_id, prospect_id=prospect_id, name=cleaned, aliases=alias_list, role=role
        )

        def action() -> None:
            self.session.add(party)
            self._search_again(prospect)

        _write(self.session, "Added prospect party", action)
        self.session.refresh(party)
        return party

    def remove_party(self, prospect_id: UUID, prospect_party_id: UUID) -> None:
        self._need_intake("edit a prospect")
        prospect = self._prospect(prospect_id)
        self._editable(prospect)
        party = self.session.execute(
            select(ProspectParty).where(
                ProspectParty.prospect_party_id == prospect_party_id,
                ProspectParty.prospect_id == prospect_id,
                ProspectParty.firm_id == self.user.firm_id,
            )
        ).scalar_one_or_none()
        if party is None:
            raise NotFound("PARTY_NOT_FOUND", "That party is not on this intake.")
        _write(self.session, "Removed prospect party", lambda: self.session.delete(party))

    # --- engagement letter ---

    def _open_hits(self, prospect_id: UUID) -> tuple[bool, int]:
        """(a search exists, number of OPEN hits in the latest search)."""
        latest = self.session.execute(
            select(ConflictSearch.search_id)
            .where(ConflictSearch.prospect_id == prospect_id, ConflictSearch.firm_id == self.user.firm_id)
            .order_by(ConflictSearch.run_at.desc(), ConflictSearch.search_id.desc())
            .limit(1)
        ).scalar_one_or_none()
        if latest is None:
            return False, 0
        count = self.session.execute(
            select(func.count())
            .select_from(ConflictHit)
            .where(ConflictHit.search_id == latest, ConflictHit.resolution == "OPEN")
        ).scalar_one()
        return True, int(count)

    def _unsearched_names(self, prospect: Prospect) -> list[str]:
        """Names and aliases of the prospect and its parties missing from the latest search (rule 5).

        Coverage is checked against the search's stored terms, not the status, so a status forced to
        CLEARED does not hide a name that was never searched. A removed party needs no new search.
        """
        terms = self.session.execute(
            select(ConflictSearch.terms)
            .where(
                ConflictSearch.prospect_id == prospect.prospect_id,
                ConflictSearch.firm_id == self.user.firm_id,
            )
            .order_by(ConflictSearch.run_at.desc(), ConflictSearch.search_id.desc())
            .limit(1)
        ).scalar_one_or_none()
        searched = {
            str(term.get("normalized"))
            for term in (terms or [])
            if isinstance(term, Mapping) and term.get("normalized")
        }
        names = [prospect.name, *(prospect.aliases or [])]
        for party in self.parties(prospect.prospect_id):
            names += [party.name, *(party.aliases or [])]
        missing: dict[str, str] = {}
        for name in names:
            normalized = normalize(name)
            if normalized and normalized not in searched:
                missing.setdefault(normalized, name)
        return list(missing.values())

    def _signer_name(self, prospect: Prospect) -> str | None:
        """The person who signs for an organization, when one is named; None means the prospect itself."""
        if prospect.kind == "ORGANIZATION" and prospect.contact_name:
            return prospect.contact_name
        return None

    def _letter(self, prospect: Prospect, attorney: User) -> EngagementLetter:
        terms: Mapping[str, Any] = prospect.terms or {}
        arrangement = prospect.billing_arrangement
        if arrangement not in ("HOURLY", "FLAT_FEE", "CONTINGENCY", "HYBRID"):
            raise AegisError(
                "ENGAGEMENT_UNSUPPORTED",
                "An engagement letter can be generated for hourly, flat fee, contingency or hybrid matters.",
            )
        rates = tuple(RateLine(r["title"], Decimal(r["rate"])) for r in terms.get("hourly_rates", ()))
        if arrangement == "HOURLY" and not rates and attorney.default_rate is not None:
            rates = (RateLine(attorney.full_name, Decimal(attorney.default_rate)),)
        hours = _decimal_term(terms, "hybrid_included_hours")
        city = f"{prospect.city}," if prospect.city else ""
        city_line = " ".join(part for part in (city, prospect.region, prospect.postal_code) if part)
        steps = terms.get("milestones", ())
        milestones = tuple(Milestone(m["description"], Decimal(m["amount"])) for m in steps)
        letter = EngagementLetter(
            firm_name=self.user.firm_name,
            firm_address_lines=(),
            firm_phone="",
            letter_date=firm_today(self.session, self.user.firm_id),
            client_name=prospect.name,
            signer_name=self._signer_name(prospect),
            client_address_lines=tuple(
                line for line in (prospect.address_line1, prospect.address_line2, city_line) if line
            ),
            matter_title=prospect.matter_title or "",
            practice_area=prospect.practice_area or "",
            attorney_name=attorney.full_name,
            attorney_title="Attorney",
            arrangement=cast(Arrangement, arrangement),
            scope=terms.get("scope", ""),
            hourly_rates=rates,
            flat_fee_amount=_decimal_term(terms, "flat_fee_amount"),
            milestones=milestones,
            contingency_percent=_decimal_term(terms, "contingency_percent"),
            costs_advanced_by_firm=bool(terms.get("costs_advanced_by_firm", True)),
            hybrid_monthly_amount=_decimal_term(terms, "hybrid_monthly_amount"),
            hybrid_included_hours=hours,
            hybrid_overage_rate=_decimal_term(terms, "hybrid_overage_rate"),
            retainer_amount=_decimal_term(terms, "retainer_amount"),
            payment_terms_days=int(terms.get("payment_terms_days", 30)),
            demo=Permission.reset_demo in self.user.permissions,
        )
        return letter

    def send_engagement(self, prospect_id: UUID) -> EngagementSent:
        """Render the letter, create the signature request and outbox message, set ENGAGEMENT_SENT."""
        self._need_intake("send an engagement letter")
        prospect = self._prospect(prospect_id)
        if prospect.status not in ("CLEARED", "WAIVED"):
            raise AegisError(
                "NOT_CLEARED",
                "The engagement letter can only be sent after the conflict search is cleared or waived.",
            )
        searched, open_hits = self._open_hits(prospect_id)
        if not searched:
            raise AegisError("SEARCH_REQUIRED", "Run a conflict search before sending the engagement letter.")
        unsearched = self._unsearched_names(prospect)
        if unsearched:
            raise AegisError(
                "SEARCH_REQUIRED",
                f"These names were not in the last conflict search: {', '.join(unsearched)}. "
                "Run a new conflict search before sending the engagement letter.",
            )
        if open_hits:
            raise AegisError(
                "UNRESOLVED_HITS",
                f"{open_hits} conflict hit(s) are still open. Resolve every hit before sending the letter.",
            )
        missing = [
            label
            for label, value in (
                ("an email address", prospect.email),
                ("a matter title", prospect.matter_title),
                ("a practice area", prospect.practice_area),
                ("a responsible attorney", prospect.responsible_attorney_id),
                ("a billing arrangement", prospect.billing_arrangement),
            )
            if not value
        ]
        if missing:
            raise AegisError("PROSPECT_INCOMPLETE", f"The prospect still needs {', '.join(missing)}.")
        assert prospect.responsible_attorney_id is not None and prospect.email is not None
        attorney = self._attorney(prospect.responsible_attorney_id)
        try:
            brand = document_brand(self.session, self.user.firm_id)
            pdf = render_engagement_letter(self._letter(prospect, attorney), brand=brand)
        except ValueError as exc:
            raise AegisError("TERMS_INCOMPLETE", f"The billing terms are incomplete: {exc}.") from None
        token = secrets.token_urlsafe(32)
        title = f"Engagement letter - {prospect.matter_title}"
        signer = self._signer_name(prospect) or prospect.name
        request = SignatureRequest(
            firm_id=self.user.firm_id,
            document_kind="ENGAGEMENT_LETTER",
            subject_id=prospect.prospect_id,
            title=title,
            document=pdf,
            document_sha256=hashlib.sha256(pdf).hexdigest(),
            signer_name=signer,
            signer_email=prospect.email,
            status="SENT",
            method="SIMULATED",
            sent_by=self.user.user_id,
            token=token,
        )
        sent_to = prospect.email
        matter_title = prospect.matter_title or ""

        def action() -> UUID:
            self.session.add(request)
            self.session.flush()
            message_id = record_message(
                self.session,
                firm_id=self.user.firm_id,
                created_by=self.user.user_id,
                kind="ENGAGEMENT_LETTER",
                to=[sent_to],
                subject=title,
                body=(
                    f"Dear {signer},\n\nPlease review and sign the attached engagement letter for "
                    f"{matter_title}.\n\nSign here: /sign/{token}\n\n{self.user.firm_name}"
                ),
                attachments=[Attachment("engagement-letter.pdf", "application/pdf", pdf)],
                related_kind="SIGNATURE_REQUEST",
                related_id=request.request_id,
            )
            prospect.status = "ENGAGEMENT_SENT"
            return message_id

        message_id = _write(self.session, "Sent engagement letter", action)
        return EngagementSent(request_id=request.request_id, token=token, message_id=message_id)

    # --- opening the matter ---

    def _allocate_sequence(self) -> int:
        highest = 0
        for number in self.session.execute(select(Client.client_number)).scalars():
            found = _CLIENT_NUMBER.match(number)
            if found:
                highest = max(highest, int(found.group(2)))
        for number in self.session.execute(select(Matter.matter_number)).scalars():
            found = _MATTER_NUMBER.match(number)
            if found:
                highest = max(highest, int(found.group(2)))
        return highest + 1

    def _next_matter_number(self, year: int, sequence: int) -> str:
        prefix = f"{year}-{sequence:04d}-"
        highest = 0
        for number in self.session.execute(
            select(Matter.matter_number).where(Matter.matter_number.like(f"{prefix}%"))
        ).scalars():
            found = _MATTER_NUMBER.match(number)
            if found:
                highest = max(highest, int(found.group(3)))
        return f"{prefix}{highest + 1:03d}"

    def _party(self, name: str, kind: str) -> Party:
        found = self.session.execute(
            select(Party)
            .where(
                Party.firm_id == self.user.firm_id,
                Party.normalized_name == func.aegis_normalize_name(name),
            )
            .order_by(Party.created_at)
            .limit(1)
        ).scalar_one_or_none()
        if found is not None:
            return found
        party = Party(firm_id=self.user.firm_id, name=name, kind=kind)
        self.session.add(party)
        self.session.flush()
        return party

    def open_matter(
        self,
        prospect_id: UUID,
        *,
        wall_user_ids: Sequence[UUID] = (),
        wall_reason: str = "",
    ) -> OpenedMatter:
        """Create the client (if new), matter, team, parties and billing terms from an ENGAGED prospect."""
        self._need(Permission.open_close_matters, "open a matter")
        prospect = self._prospect(prospect_id)
        if prospect.status != "ENGAGED":
            raise AegisError("NOT_ENGAGED", "A matter can only be opened once the letter is signed.")
        if wall_user_ids and not wall_reason.strip():
            raise AegisError("WALL_REASON_REQUIRED", "An ethical wall needs a reason.")
        if not (
            prospect.matter_title
            and prospect.practice_area
            and prospect.responsible_attorney_id
            and prospect.billing_arrangement
        ):
            raise AegisError(
                "PROSPECT_INCOMPLETE",
                "The prospect needs a matter title, practice area, attorney and billing arrangement.",
            )
        attorney_id = prospect.responsible_attorney_id
        self._attorney(attorney_id)
        terms: Mapping[str, Any] = prospect.terms or {}
        prospect_parties = self.parties(prospect_id)
        signed_at = self.session.execute(
            select(func.max(SignatureRequest.completed_at)).where(
                SignatureRequest.subject_id == prospect_id, SignatureRequest.status == "SIGNED"
            )
        ).scalar_one()
        today = firm_today(self.session, self.user.firm_id)
        result: list[OpenedMatter] = []

        def action() -> None:
            existing = self.session.execute(
                select(Client)
                .where(
                    Client.firm_id == self.user.firm_id,
                    func.aegis_normalize_name(Client.legal_name) == prospect.normalized_name,
                )
                .order_by(Client.created_at)
                .limit(1)
            ).scalar_one_or_none()
            client_party = self._party(prospect.name, prospect.kind)
            if existing is None:
                sequence = self._allocate_sequence()
                year = today.year
                client = Client(
                    firm_id=self.user.firm_id,
                    client_number=f"CL-{year}-{sequence:04d}",
                    client_type="INDIVIDUAL" if prospect.kind == "PERSON" else "CORPORATE",
                    legal_name=prospect.name,
                    status="ACTIVE",
                    originating_attorney_id=attorney_id,
                    payment_terms_days=int(terms.get("payment_terms_days", 30)),
                )
                self.session.add(client)
                self.session.flush()
                self.session.add(
                    ClientContact(
                        firm_id=self.user.firm_id,
                        client_id=client.client_id,
                        full_name=prospect.name,
                        email=prospect.email,
                        phone=prospect.phone,
                        address_line1=prospect.address_line1,
                        address_line2=prospect.address_line2,
                        city=prospect.city,
                        region=prospect.region,
                        postal_code=prospect.postal_code,
                        country=prospect.country,
                        is_primary=True,
                        receives_invoices=prospect.email is not None,
                    )
                )
            else:
                client = existing
                found = _CLIENT_NUMBER.match(client.client_number)
                if found:
                    year, sequence = int(found.group(1)), int(found.group(2))
                else:
                    year, sequence = today.year, self._allocate_sequence()
            matter = Matter(
                firm_id=self.user.firm_id,
                client_id=client.client_id,
                matter_number=self._next_matter_number(year, sequence),
                title=prospect.matter_title,
                practice_area=prospect.practice_area,
                billing_arrangement=prospect.billing_arrangement,
                status="OPEN",
                responsible_attorney_id=attorney_id,
                opened_date=today,
                engagement_signed_at=signed_at,
                contingency_percent=_decimal_term(terms, "contingency_percent"),
            )
            self.session.add(matter)
            self.session.flush()
            self.session.add(
                MatterTeamMember(
                    matter_id=matter.matter_id,
                    user_id=attorney_id,
                    firm_id=self.user.firm_id,
                    team_role="RESPONSIBLE",
                )
            )
            links: set[tuple[UUID, str]] = {(client_party.party_id, "CLIENT")}
            for member in prospect_parties:
                is_org = member.role in ("INSURER", "OPPOSING_COUNSEL") or _ORGANIZATION_WORD.search(
                    member.name
                )
                kind = "ORGANIZATION" if is_org else "PERSON"
                links.add((self._party(member.name, kind).party_id, member.role))
            for party_id, role in sorted(links, key=lambda pair: (pair[1], str(pair[0]))):
                self.session.add(
                    MatterParty(
                        matter_id=matter.matter_id, party_id=party_id, firm_id=self.user.firm_id, role=role
                    )
                )
            self._billing_terms(matter.matter_id, terms)
            for user_id in dict.fromkeys(wall_user_ids):
                self.session.add(
                    EthicalWall(
                        firm_id=self.user.firm_id,
                        matter_id=matter.matter_id,
                        user_id=user_id,
                        reason=wall_reason.strip(),
                        created_by=self.user.user_id,
                    )
                )
            prospect.opened_matter_id = matter.matter_id
            prospect.status = "OPENED"
            result.append(
                OpenedMatter(
                    matter_id=matter.matter_id,
                    matter_number=matter.matter_number,
                    client_id=client.client_id,
                    client_number=client.client_number,
                    new_client=existing is None,
                )
            )

        _write(self.session, "Opened matter from intake", action)
        return result[0]

    def _billing_terms(self, matter_id: UUID, terms: Mapping[str, Any]) -> None:
        milestones = terms.get("milestones", [])
        bill_on = terms.get("flat_fee_bill_on")
        flat = _decimal_term(terms, "flat_fee_amount")
        if flat is not None and bill_on is None:
            bill_on = "MILESTONES" if milestones else "COMPLETION"
        hours = _decimal_term(terms, "hybrid_included_hours")
        retainer = _decimal_term(terms, "retainer_amount")
        self.session.add(
            MatterBillingTerms(
                matter_id=matter_id,
                firm_id=self.user.firm_id,
                flat_fee_amount=flat,
                flat_fee_bill_on=bill_on if flat is not None else None,
                hybrid_monthly_amount=_decimal_term(terms, "hybrid_monthly_amount"),
                hybrid_included_minutes=None if hours is None else int(hours * 60),
                budget_amount=_decimal_term(terms, "budget_amount"),
                trust_apply_consent="YES" if retainer is not None and retainer > 0 else "NO",
            )
        )
        self.session.flush()
        if flat is not None and milestones:
            for sequence, row in enumerate(milestones, start=1):
                self.session.add(
                    MatterFeeMilestone(
                        firm_id=self.user.firm_id,
                        matter_id=matter_id,
                        description=row["description"],
                        amount=Decimal(row["amount"]),
                        sequence=sequence,
                    )
                )


class SigningService:
    """The demo e-signature simulator. The token is the credential; no signed-in user is needed."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def _firm_of(self, token: str) -> UUID:
        if len(token) < MIN_TOKEN_LENGTH:
            raise NotFound("SIGNING_LINK_NOT_FOUND", "This signing link is not valid.")
        with self.engine.connect() as connection:
            firm_id = connection.execute(
                text("SELECT firm_id FROM signature_requests WHERE token = :token"), {"token": token}
            ).scalar_one_or_none()
        if firm_id is None:
            raise NotFound("SIGNING_LINK_NOT_FOUND", "This signing link is not valid.")
        return UUID(str(firm_id))

    @contextmanager
    def _open(self, token: str) -> Iterator[tuple[Session, SignatureRequest]]:
        with firm_session(self.engine, self._firm_of(token), None) as session:
            request = session.execute(
                select(SignatureRequest).where(SignatureRequest.token == token)
            ).scalar_one_or_none()
            if request is None:
                raise NotFound("SIGNING_LINK_NOT_FOUND", "This signing link is not valid.")
            yield session, request

    @staticmethod
    def _need_open(request: SignatureRequest) -> None:
        if request.status != "SENT":
            raise AegisError(
                "SIGNATURE_ALREADY_COMPLETED",
                f"This letter is already {request.status.lower()} and the link can't be used again.",
            )

    def signing_request(self, token: str) -> SigningPage:
        with self._open(token) as (session, request):
            firm_name = session.execute(select(Firm.name).where(Firm.firm_id == request.firm_id)).scalar_one()
            return SigningPage(
                request_id=request.request_id,
                title=request.title,
                firm_name=firm_name,
                signer_name=request.signer_name,
                status=request.status,
                can_sign=request.status == "SENT",
                document=bytes(request.document),
                document_sha256=request.document_sha256,
                sent_at=request.sent_at,
                completed_at=request.completed_at,
                decline_reason=request.decline_reason,
            )

    def _prospect(self, session: Session, request: SignatureRequest) -> Prospect:
        prospect = session.execute(
            select(Prospect).where(Prospect.prospect_id == request.subject_id)
        ).scalar_one_or_none()
        if prospect is None or prospect.status != "ENGAGEMENT_SENT":
            raise AegisError("LETTER_NOT_PENDING", "This letter is no longer waiting for a signature.")
        return prospect

    def sign(self, token: str, signer_name: str) -> SigningPage:
        """Record the signature (method SIMULATED); the prospect becomes ENGAGED."""
        name = signer_name.strip()
        if not name:
            raise AegisError("SIGNER_NAME_REQUIRED", "Type your full name to sign.")
        if len(name) > 200:
            raise AegisError("VALUE_TOO_LONG", "The name is too long.")
        with self._open(token) as (session, request):
            self._need_open(request)
            if request.document_kind == "CLOSING_STATEMENT":
                statement = self._statement(session, request)

                def statement_action() -> None:
                    now = datetime.now(UTC)
                    request.status = "SIGNED"
                    request.method = "SIMULATED"
                    request.signer_name = name
                    request.completed_at = now
                    statement.status = "SIGNED"
                    statement.signed_at = now

                _write(session, "Closing statement signed (simulated)", statement_action)
            else:
                prospect = self._prospect(session, request)

                def action() -> None:
                    request.status = "SIGNED"
                    request.method = "SIMULATED"
                    request.signer_name = name
                    request.completed_at = datetime.now(UTC)
                    prospect.status = "ENGAGED"

                _write(session, "Engagement letter signed (simulated)", action)
        return self.signing_request(token)

    @staticmethod
    def _statement(session: Session, request: SignatureRequest) -> SettlementStatement:
        statement = session.execute(
            select(SettlementStatement).where(SettlementStatement.signature_request_id == request.request_id)
        ).scalar_one_or_none()
        if statement is None or statement.status != "SENT":
            raise AegisError("STATEMENT_NOT_PENDING", "This statement is no longer waiting for a signature.")
        return statement

    def decline(self, token: str, reason: str) -> SigningPage:
        """Record the refusal; the prospect goes back to CLEARED or WAIVED with the reason."""
        cleaned = reason.strip()
        if not cleaned:
            raise AegisError("REASON_REQUIRED", "Say why the letter is being declined.")
        with self._open(token) as (session, request):
            self._need_open(request)
            if request.document_kind == "CLOSING_STATEMENT":
                # The statement stays SENT (no move back to DRAFT); staff can void it and prepare a new one.
                self._statement(session, request)

                def statement_action() -> None:
                    request.status = "DECLINED"
                    request.decline_reason = cleaned
                    request.completed_at = datetime.now(UTC)

                _write(session, "Closing statement declined (simulated)", statement_action)
            else:
                prospect = self._prospect(session, request)

                def action() -> None:
                    request.status = "DECLINED"
                    request.decline_reason = cleaned
                    request.completed_at = datetime.now(UTC)
                    prospect.declined_reason = cleaned
                    prospect.status = _restored_status(session, prospect.prospect_id)

                _write(session, "Engagement letter declined (simulated)", action)
        return self.signing_request(token)
