"""Stored invoices mapped to the PDF renderer and the LEDES 1998B writer.

``invoice_doc`` reads an invoice, its lines, the firm, the payer and the matter and builds an
``aegis.billing.pdf.InvoiceDoc``; ``ledes_text`` builds LEDES 1998B text for one or more invoices.
``can_view`` / ``require_view`` decide who may download them: users with ``view_firm_financials``
may download any invoice they are not walled from; everyone else only invoices of matters they
are on (the matter team or the responsible attorney).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from aegis.auth.permissions import Permission, is_walled, require_matter_access
from aegis.billing.ledes import LedesInvoice, LedesLine, write_ledes_1998b
from aegis.billing.pdf import (
    FirmInfo,
    InvoiceDoc,
    Layout,
    Line,
    LineKind,
    Party,
    TrustBlock,
    render_invoice_pdf,
)
from aegis.branding.documents import document_brand
from aegis.errors import NotFound, PermissionDenied
from aegis.models.billing import Invoice, InvoiceLine, MatterSplitPayer
from aegis.models.matters import Matter, MatterTeamMember
from aegis.models.parties import Client, ClientContact
from aegis.models.platform import Firm, User
from aegis.models.trust import MatterTrustBalance
from aegis.trust.service import TrustService
from aegis.web.session import SessionUser

__all__ = [
    "DEMO_FIRM",
    "DEMO_FIRM_NAME",
    "DEMO_LAW_FIRM_ID",
    "InvoiceNotFound",
    "can_view",
    "initials",
    "invoice_doc",
    "ledes_text",
    "pdf_bytes",
    "pdf_filename",
    "require_view",
    "split_note",
]

ZERO = Decimal("0.00")
DEMO_FIRM_NAME = "Hale & Whitcombe LLP"
# docs/demo-edition.md sections 3 and 4: the demo firm's office, main line and billing address.
DEMO_FIRM = FirmInfo(
    name=DEMO_FIRM_NAME,
    address_lines=["400 Harbor Street, Suite 1200", "Bayview, WM 99991"],
    phone="(555) 555-0100",
    email="billing@example.com",
    tax_note=None,
)
DEMO_REMITTANCE = [
    f"Make checks payable to {DEMO_FIRM_NAME}.",
    "Mail to 400 Harbor Street, Suite 1200, Bayview, WM 99991.",
    "Payment is due within 30 days. Questions: billing@example.com or (555) 555-0100.",
]
# An EIN-form number that is never issued (docs/demo-edition.md section 3).
DEMO_LAW_FIRM_ID = "99-9999999"

_KINDS: dict[str, LineKind] = {
    "TIME": "FEE",
    "EXPENSE": "EXPENSE",
    "FLAT_FEE": "FLAT",
    "HYBRID_FEE": "FLAT",
    "ADJUSTMENT": "ADJUSTMENT",
    "CREDIT": "ADJUSTMENT",
}
_LEDES_TYPES: dict[str, str] = {
    "TIME": "F",
    "EXPENSE": "E",
    "FLAT_FEE": "F",
    "HYBRID_FEE": "F",
    "ADJUSTMENT": "IF",
    "CREDIT": "IF",
}


class InvoiceNotFound(NotFound):
    def __init__(self) -> None:
        super().__init__("INVOICE_NOT_FOUND", "That invoice does not exist. Reload the list and try again.")


@dataclass(frozen=True)
class _Loaded:
    invoice: Invoice
    matter: Matter
    payer: Client
    firm: Firm
    lines: list[InvoiceLine]
    names: dict[UUID, str]


# --- permissions ---


def _load_invoice(session: Session, firm_id: UUID, invoice_id: UUID) -> Invoice:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None or invoice.firm_id != firm_id:
        raise InvoiceNotFound
    return invoice


def _on_matter(session: Session, user_id: UUID, matter_id: UUID) -> bool:
    on_team = session.execute(
        select(
            exists().where(MatterTeamMember.matter_id == matter_id, MatterTeamMember.user_id == user_id)
        )
    ).scalar_one()
    if on_team:
        return True
    responsible = session.execute(
        select(Matter.responsible_attorney_id).where(Matter.matter_id == matter_id)
    ).scalar_one_or_none()
    return bool(responsible == user_id)


def can_view(session: Session, user: SessionUser, invoice_id: UUID) -> bool:
    """True when the user may download the invoice. Raises ``INVOICE_NOT_FOUND`` when there is none."""
    invoice = _load_invoice(session, user.firm_id, invoice_id)
    if is_walled(session, user.user_id, invoice.matter_id):
        return False
    if Permission.view_firm_financials in user.permissions:
        return True
    return _on_matter(session, user.user_id, invoice.matter_id)


def require_view(session: Session, user: SessionUser, invoice_ids: Sequence[UUID]) -> None:
    """Refuse with ``PERMISSION_DENIED`` unless the user may download every one of the invoices."""
    for invoice_id in dict.fromkeys(invoice_ids):
        invoice = _load_invoice(session, user.firm_id, invoice_id)
        require_matter_access(session, user.user_id, invoice.matter_id)
        if not can_view(session, user, invoice_id):
            raise PermissionDenied(
                "PERMISSION_DENIED",
                "You can only download invoices of matters you work on. "
                "Ask a billing administrator for a copy.",
            )


# --- loading ---


def initials(full_name: str | None) -> str:
    """'Eleanor Vance' -> 'EV': the first letters of the first and last names, upper case."""
    words = [w for w in (full_name or "").replace(".", " ").split() if w[:1].isalpha()]
    if not words:
        return ""
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[-1][0]).upper()


def _client_name(client: Client) -> str:
    return client.display_name or client.legal_name


def _load(session: Session, invoice_id: UUID) -> _Loaded:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise InvoiceNotFound
    matter = session.get(Matter, invoice.matter_id)
    payer = session.get(Client, invoice.bill_to_client_id)
    firm = session.get(Firm, invoice.firm_id)
    if matter is None or payer is None or firm is None:
        raise InvoiceNotFound
    lines = list(
        session.execute(
            select(InvoiceLine)
            .where(InvoiceLine.invoice_id == invoice_id)
            .order_by(InvoiceLine.sort_order, InvoiceLine.line_date, InvoiceLine.invoice_line_id)
        ).scalars()
    )
    people = {ln.timekeeper_id for ln in lines if ln.timekeeper_id is not None}
    names: dict[UUID, str] = {}
    if people:
        names = dict(
            session.execute(select(User.user_id, User.full_name).where(User.user_id.in_(people)))
            .tuples()
            .all()
        )
    return _Loaded(invoice, matter, payer, firm, lines, names)


def _timekeeper_name(line: InvoiceLine, names: dict[UUID, str]) -> str:
    if line.timekeeper_id is not None and line.timekeeper_id in names:
        return line.timekeeper_name or names[line.timekeeper_id]
    return line.timekeeper_name or ""


def _timekeeper_initials(line: InvoiceLine, names: dict[UUID, str]) -> str:
    if line.timekeeper_id is not None and line.timekeeper_id in names:
        return initials(names[line.timekeeper_id])
    return initials(line.timekeeper_name)


def _primary_contact(session: Session, client_id: UUID) -> ClientContact | None:
    return session.execute(
        select(ClientContact)
        .where(ClientContact.client_id == client_id)
        .order_by(
            ClientContact.is_primary.desc(),
            ClientContact.receives_invoices.desc(),
            ClientContact.created_at,
            ClientContact.contact_id,
        )
        .limit(1)
    ).scalar_one_or_none()


def _address_lines(contact: ClientContact | None) -> list[str]:
    if contact is None:
        return []
    lines = [x for x in (contact.address_line1, contact.address_line2) if x]
    region = " ".join(x for x in (contact.region, contact.postal_code) if x)
    city = ", ".join(x for x in (contact.city, region) if x)
    if city:
        lines.append(city)
    if contact.country and contact.country.strip().upper() != "US":
        lines.append(contact.country.strip().upper())
    return lines


def _bill_to(session: Session, payer: Client) -> Party:
    contact = _primary_contact(session, payer.client_id)
    name = _client_name(payer)
    attention = None
    if contact is not None and contact.full_name and contact.full_name != name:
        attention = contact.full_name
    return Party(name=name, attention=attention, address_lines=_address_lines(contact))


def _percent_text(value: Decimal) -> str:
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def split_note(session: Session, invoice: Invoice) -> str | None:
    """The note on a split invoice, naming the other payer(s); None when this payer pays 100%."""
    if invoice.split_percent >= 100:
        return None
    others = list(
        session.execute(
            select(Client)
            .join(MatterSplitPayer, MatterSplitPayer.client_id == Client.client_id)
            .where(
                MatterSplitPayer.matter_id == invoice.matter_id,
                MatterSplitPayer.client_id != invoice.bill_to_client_id,
            )
            .order_by(
                MatterSplitPayer.is_primary.desc(), MatterSplitPayer.percent.desc(), Client.legal_name
            )
        ).scalars()
    )
    if not others:
        others = list(
            session.execute(
                select(Client)
                .join(Invoice, Invoice.bill_to_client_id == Client.client_id)
                .where(
                    Invoice.matter_id == invoice.matter_id,
                    Invoice.bill_to_client_id != invoice.bill_to_client_id,
                    Invoice.invoice_date == invoice.invoice_date,
                )
                .distinct()
            ).scalars()
        )
    who = " and ".join(_client_name(c) for c in others) or "the other payer on this matter"
    percent = _percent_text(invoice.split_percent)
    return (
        f"This invoice is {percent}% of the fees and costs for this matter; "
        f"the balance is billed to {who}."
    )


def _trust_block(session: Session, matter_id: UUID) -> TrustBlock | None:
    has_row = session.execute(
        select(exists().where(MatterTrustBalance.matter_id == matter_id))
    ).scalar_one()
    if not has_row:
        return None
    balance = TrustService(session).balance(matter_id).balance
    return TrustBlock(opening=balance, applied=ZERO, closing=balance)


def _firm_info(firm: Firm, is_demo: bool) -> FirmInfo:
    if is_demo or firm.name == DEMO_FIRM_NAME:
        return FirmInfo(
            name=firm.name,
            address_lines=list(DEMO_FIRM.address_lines),
            phone=DEMO_FIRM.phone,
            email=DEMO_FIRM.email,
            tax_note=None,
        )
    return FirmInfo(name=firm.name, address_lines=[], phone="", email="", tax_note=None)


def _pdf_line(line: InvoiceLine, names: dict[UUID, str]) -> Line:
    kind = _KINDS.get(line.source, "ADJUSTMENT")
    is_fee = line.source == "TIME"
    return Line(
        line_date=line.line_date,
        timekeeper_initials=_timekeeper_initials(line, names) if is_fee else "",
        timekeeper_name=_timekeeper_name(line, names) if is_fee else "",
        description=line.description,
        task_code=line.task_code if is_fee else (line.expense_code if kind == "EXPENSE" else None),
        activity_code=line.activity_code if is_fee else None,
        hours=line.quantity if is_fee else None,
        rate=line.rate if is_fee else None,
        amount=line.amount,
        kind=kind,
        writedown=line.writedown_amount or ZERO,
    )


def invoice_doc(session: Session, invoice_id: UUID, is_demo: bool) -> InvoiceDoc:
    """The stored invoice as an ``InvoiceDoc`` ready for ``render_invoice_pdf``."""
    loaded = _load(session, invoice_id)
    invoice, matter = loaded.invoice, loaded.matter
    demo_firm = is_demo or loaded.firm.name == DEMO_FIRM_NAME
    layout: Layout = "STANDARD_DETAIL"
    if invoice.layout == "SUMMARY_BY_TIMEKEEPER":
        layout = "SUMMARY_BY_TIMEKEEPER"
    return InvoiceDoc(
        firm=_firm_info(loaded.firm, is_demo),
        bill_to=_bill_to(session, loaded.payer),
        invoice_number=invoice.invoice_number or "DRAFT",
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        period_start=invoice.period_start or invoice.invoice_date,
        period_end=invoice.period_end or invoice.invoice_date,
        matter_number=matter.matter_number,
        matter_title=matter.title,
        layout=layout,
        lines=[_pdf_line(ln, loaded.names) for ln in loaded.lines],
        fees_total=invoice.fees_total,
        expenses_total=invoice.expenses_total,
        adjustments_total=invoice.adjustments_total,
        total=invoice.total,
        claim_number=matter.claim_number,
        split_note=split_note(session, invoice),
        trust=_trust_block(session, matter.matter_id),
        account=None,
        remittance_lines=list(DEMO_REMITTANCE) if demo_firm else [],
        is_demo=is_demo,
    )


def pdf_bytes(session: Session, invoice_id: UUID, is_demo: bool, compress: bool = True) -> bytes:
    """The stored invoice rendered to PDF bytes."""
    doc = invoice_doc(session, invoice_id, is_demo)
    invoice = _load_invoice_row(session, invoice_id)
    brand = document_brand(session, invoice.firm_id)
    return render_invoice_pdf(doc, compress=compress, brand=brand)


def _load_invoice_row(session: Session, invoice_id: UUID) -> Invoice:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise InvoiceNotFound
    return invoice


def pdf_filename(session: Session, invoice_id: UUID) -> str:
    """'INV-26-1187.pdf' (or 'invoice-<id>.pdf' for a draft without a number)."""
    number = session.execute(
        select(Invoice.invoice_number).where(Invoice.invoice_id == invoice_id)
    ).scalar_one_or_none()
    safe = "".join(ch for ch in (number or "") if ch.isalnum() or ch in "-_")
    return f"{safe or f'invoice-{invoice_id}'}.pdf"


# --- LEDES ---


def _ledes_line(line: InvoiceLine, names: dict[UUID, str]) -> LedesLine:
    writedown = line.writedown_amount or ZERO
    is_fee = line.source == "TIME"
    if line.source in ("TIME", "EXPENSE"):
        units = line.quantity
        unit_cost = line.rate if line.rate is not None else line.amount
    else:
        units = Decimal(1)
        unit_cost = line.amount
    return LedesLine(
        line_type=_LEDES_TYPES.get(line.source, "IF"),
        units=units,
        unit_cost=unit_cost,
        adjustment=-writedown if writedown else ZERO,
        total=line.amount - writedown,
        line_date=line.line_date,
        task_code=(line.task_code or "") if is_fee else "",
        expense_code=(line.expense_code or "") if line.source == "EXPENSE" else "",
        activity_code=(line.activity_code or "") if is_fee else "",
        timekeeper_id=_timekeeper_initials(line, names) if is_fee else "",
        timekeeper_name=_timekeeper_name(line, names) if is_fee else "",
        timekeeper_class=(line.timekeeper_class or "") if is_fee else "",
        description=line.description,
    )


def _ledes_invoice(session: Session, invoice_id: UUID, law_firm_id: str | None) -> LedesInvoice:
    loaded = _load(session, invoice_id)
    invoice, matter = loaded.invoice, loaded.matter
    firm_id = law_firm_id
    if firm_id is None:
        firm_id = DEMO_LAW_FIRM_ID if loaded.firm.name == DEMO_FIRM_NAME else ""
    return LedesInvoice(
        invoice_date=invoice.invoice_date,
        invoice_number=invoice.invoice_number or "",
        client_id=loaded.payer.client_number,
        law_firm_matter_id=matter.matter_number,
        client_matter_id=matter.claim_number or matter.matter_number,
        billing_start=invoice.period_start or invoice.invoice_date,
        billing_end=invoice.period_end or invoice.invoice_date,
        description=f"Legal services: {matter.title}",
        law_firm_id=firm_id,
        lines=[_ledes_line(ln, loaded.names) for ln in loaded.lines],
    )


def ledes_text(session: Session, invoice_ids: Sequence[UUID], law_firm_id: str | None = None) -> str:
    """LEDES 1998B text for the invoices, in the order given (duplicates once)."""
    ids = list(dict.fromkeys(invoice_ids))
    if not ids:
        raise NotFound("INVOICE_NOT_FOUND", "Pick at least one invoice to export as LEDES.")
    return write_ledes_1998b([_ledes_invoice(session, i, law_firm_id) for i in ids])
