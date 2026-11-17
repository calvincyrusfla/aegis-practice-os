"""The firm's branding as the PDF renderers use it: letterhead lines, logo, colours, footer note.

Pure helpers plus ``document_brand``, which reads the stored branding. Renderers take an optional
``DocumentBrand``; without one they keep the standard Aegis look.
"""

from __future__ import annotations

import io
import uuid
from dataclasses import dataclass
from typing import Any

from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.platypus import Image, Paragraph
from sqlalchemy.orm import Session

from aegis.branding.service import get_branding, letterhead_for, stored_image

__all__ = [
    "LOGO_MAX_WIDTH",
    "POWERED_BY",
    "DocumentBrand",
    "contact_line",
    "document_brand",
    "letterhead_lines",
    "logo_flowable",
    "primary_color",
    "recolor",
    "tinted",
]

LOGO_MAX_WIDTH = 40 * mm
POWERED_BY = "Powered by Aegis"
PNG_MIME = "image/png"


@dataclass(frozen=True)
class DocumentBrand:
    firm_name: str
    address_lines: tuple[str, ...] = ()
    phone: str | None = None
    email: str | None = None
    website: str | None = None
    primary_color: str = "#1E3A5F"
    accent_color: str = "#C8A464"
    logo_png: bytes | None = None
    show_powered_by: bool = True


def document_brand(session: Session, firm_id: uuid.UUID) -> DocumentBrand:
    """The firm's brand for its PDFs. An SVG logo is skipped: only a PNG goes on a page."""
    view = get_branding(session, firm_id)
    head = letterhead_for(session, firm_id)
    image = stored_image(session, firm_id, "logo")
    logo = image[0] if image is not None and image[1] == PNG_MIME else None
    return DocumentBrand(
        firm_name=str(head.get("firm_name") or ""),
        address_lines=tuple(str(x) for x in head.get("address_lines") or ()),
        phone=head.get("phone") or None,
        email=head.get("email") or None,
        website=head.get("website") or None,
        primary_color=view.primary_color,
        accent_color=view.accent_color,
        logo_png=logo,
        show_powered_by=view.show_powered_by,
    )


def contact_line(brand: DocumentBrand) -> str:
    """'phone | email | website' with the missing parts left out."""
    return "  |  ".join(x for x in (brand.phone, brand.email, brand.website) if x)


def letterhead_lines(brand: DocumentBrand) -> list[str]:
    """The address lines followed by the contact line."""
    return [*brand.address_lines, contact_line(brand)]


def primary_color(brand: DocumentBrand) -> Any:
    return colors.HexColor(brand.primary_color)


def tinted(style: ParagraphStyle, brand: DocumentBrand) -> ParagraphStyle:
    """A copy of the style in the brand's primary colour."""
    return style.clone(style.name + "Brand", textColor=primary_color(brand))


def recolor(story: list[Any], old: ParagraphStyle, brand: DocumentBrand) -> list[Any]:
    """The story with every top-level paragraph in the ``old`` style set in the primary colour."""
    new = tinted(old, brand)
    return [Paragraph(x.text, new) if isinstance(x, Paragraph) and x.style is old else x for x in story]


def logo_flowable(brand: DocumentBrand | None) -> Image | None:
    """The logo at most 40 mm wide, aspect kept; None without a usable PNG logo."""
    if brand is None or not brand.logo_png:
        return None
    try:
        width, height = ImageReader(io.BytesIO(brand.logo_png)).getSize()
        if width <= 0 or height <= 0:
            return None
        scale = LOGO_MAX_WIDTH / width
        image = Image(io.BytesIO(brand.logo_png), width=width * scale, height=height * scale)
    except Exception:  # an unreadable logo must not stop the document
        return None
    image.hAlign = "LEFT"
    return image
