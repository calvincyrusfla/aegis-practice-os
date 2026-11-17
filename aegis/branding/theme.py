"""Pure branding helpers: colour validation, WCAG contrast, theme tokens and safe logo checks.

Standard library only. The token names match ``aegis/web/static/css/tokens.css``; with the default colours
``theme_tokens`` reproduces the current Aegis values exactly.
"""

from __future__ import annotations

import colorsys
import re
import struct
import xml.etree.ElementTree as ET

from aegis.errors import AegisError

DEFAULT_PRIMARY = "#1E3A5F"  # --navy-700
DEFAULT_ACCENT = "#C8A464"  # --wheat-500 (gold fill)
DEFAULT_BAR = "#0F1E36"  # --navy-900, the title bar and nav background
WHITE = "#FFFFFF"
DARK_TEXT = "#0F1E36"  # the darkest text colour in tokens.css (--navy-900)

MIN_TEXT_CONTRAST = 4.5
MIN_PAIR_CONTRAST = 1.3
HOVER_DARKEN = 0.08
ACTIVE_DARKEN = 0.14
BAR_DARKEN = 0.11

MAX_LOGO_BYTES = 512 * 1024
MIN_LOGO_SIDE = 64
MAX_LOGO_SIDE = 2048

PNG_MIME = "image/png"
SVG_MIME = "image/svg+xml"

_HEX_RE = re.compile(r"#[0-9A-Fa-f]{6}")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_XML_DECL_RE = re.compile(r"<\?xml[^>]*?encoding\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
_LENGTH_RE = re.compile(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(px)?\s*")


# ---------------------------------------------------------------- colours


def parse_hex(value: str) -> tuple[int, int, int]:
    """Return ``(r, g, b)`` for a ``#RRGGBB`` colour; raise ``BAD_COLOR`` for anything else."""
    if not isinstance(value, str) or not _HEX_RE.fullmatch(value):
        raise AegisError(
            "BAD_COLOR", f"{value!r} is not a colour. Use the form #RRGGBB, for example #1E3A5F."
        )
    return int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16)


def _to_hex(rgb: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


def _normalise(value: str) -> str:
    return _to_hex(parse_hex(value))


def _channel(c: int) -> float:
    s = c / 255
    return s / 12.92 if s <= 0.04045 else float(((s + 0.055) / 1.055) ** 2.4)


def relative_luminance(color: str) -> float:
    """WCAG 2.1 relative luminance of a ``#RRGGBB`` colour."""
    r, g, b = parse_hex(color)
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def contrast_ratio(a: str, b: str) -> float:
    """WCAG 2.1 contrast ratio between two colours (1.0 to 21.0)."""
    la, lb = relative_luminance(a), relative_luminance(b)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def readable_on(color: str) -> str:
    """The text colour (white or the darkest token text colour) with the higher contrast on ``color``."""
    if contrast_ratio(color, WHITE) >= contrast_ratio(color, DARK_TEXT):
        return WHITE
    return DARK_TEXT


def check_pair(primary: str, accent: str) -> list[str]:
    """Warnings for a primary/accent pair: unreadable text on either, or colours too alike."""
    primary, accent = _normalise(primary), _normalise(accent)
    warnings: list[str] = []
    for label, color in (("primary", primary), ("accent", accent)):
        ratio = contrast_ratio(color, readable_on(color))
        if ratio < MIN_TEXT_CONTRAST:
            warnings.append(
                f"Text on the {label} colour {color} has a contrast of {ratio:.2f}:1, "
                f"below the {MIN_TEXT_CONTRAST}:1 minimum. Pick a darker or lighter colour."
            )
    pair = contrast_ratio(primary, accent)
    if pair < MIN_PAIR_CONTRAST:
        warnings.append(
            f"The primary {primary} and accent {accent} colours are too similar ({pair:.2f}:1). "
            "Pick an accent that stands apart from the primary colour."
        )
    return warnings


def darken(color: str, amount: float) -> str:
    """Lower the HSL lightness of ``color`` by ``amount`` (0 to 1, absolute), keeping hue and saturation."""
    r, g, b = parse_hex(color)
    h, lightness, s = colorsys.rgb_to_hls(r / 255, g / 255, b / 255)
    lightness = max(0.0, lightness - amount)
    nr, ng, nb = colorsys.hls_to_rgb(h, lightness, s)
    return _to_hex((_clamp(nr), _clamp(ng), _clamp(nb)))


def _clamp(v: float) -> int:
    return max(0, min(255, round(v * 255)))


# ---------------------------------------------------------------- tokens


def theme_tokens(primary: str = DEFAULT_PRIMARY, accent: str = DEFAULT_ACCENT) -> dict[str, str]:
    """CSS custom properties overriding the brand colour tokens of tokens.css.

    Hover and active shades are the colour with its HSL lightness lowered by 8 and 14 points. The title
    bar and navigation use a darker shade of the primary colour (exactly --navy-900 for the default).
    """
    primary, accent = _normalise(primary), _normalise(accent)
    bar = DEFAULT_BAR if primary == DEFAULT_PRIMARY else darken(primary, BAR_DARKEN)
    bar_ink = readable_on(bar)
    return {
        "--color-primary": primary,
        "--color-primary-hover": darken(primary, HOVER_DARKEN),
        "--color-primary-active": darken(primary, ACTIVE_DARKEN),
        "--color-primary-ink": readable_on(primary),
        "--color-accent-text": primary,
        "--color-focus": primary,
        "--color-gold-fill": accent,
        "--color-gold-fill-hover": darken(accent, HOVER_DARKEN),
        "--color-gold-fill-active": darken(accent, ACTIVE_DARKEN),
        "--color-gold-fill-ink": readable_on(accent),
        "--color-bar": bar,
        "--color-bar-ink": bar_ink,
        "--color-nav": bar,
        "--color-nav-active": primary,
        "--color-nav-active-ink": readable_on(primary),
    }


def css_for(tokens: dict[str, str]) -> str:
    """Render tokens as a ``:root{...}`` rule. Names and values are checked so nothing can break out."""
    parts: list[str] = []
    for name, value in tokens.items():
        if not re.fullmatch(r"--[a-z0-9-]+", name):
            raise AegisError("BAD_COLOR", f"{name!r} is not a CSS custom property name.")
        parts.append(f"{name}:{_normalise(value)};")
    return ":root{" + "".join(parts) + "}"


# ---------------------------------------------------------------- logos


def _bad_logo(reason: str) -> AegisError:
    return AegisError("BAD_LOGO", reason)


def _check_side(width: int, height: int) -> None:
    for label, side in (("width", width), ("height", height)):
        if not MIN_LOGO_SIDE <= side <= MAX_LOGO_SIDE:
            raise _bad_logo(
                f"The logo {label} is {side} px; it must be between {MIN_LOGO_SIDE} and {MAX_LOGO_SIDE} px."
            )


def _png_size(data: bytes) -> tuple[int, int]:
    if len(data) < 33 or not data.startswith(_PNG_SIGNATURE):
        raise _bad_logo("The file is not a PNG image.")
    length, chunk_type = struct.unpack(">I4s", data[8:16])
    if chunk_type != b"IHDR" or length != 13:
        raise _bad_logo("The PNG file is damaged: its first chunk is not a valid IHDR header.")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1].lower()


def _decode_svg(data: bytes) -> str:
    """Decode an SVG as UTF-8 only, so the DOCTYPE/ENTITY scan sees exactly what the parser parses."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise _bad_logo("The SVG must be saved as UTF-8 text.") from None
    if "\x00" in text:
        # UTF-16 or UTF-32 without a byte order mark decodes as UTF-8 with NUL characters.
        raise _bad_logo("The SVG must be saved as UTF-8 text.")
    match = _XML_DECL_RE.match(text.lstrip())
    if match and match.group(1).strip().lower() not in ("utf-8", "utf8"):
        raise _bad_logo("The SVG must be saved as UTF-8 text.")
    lowered = text.lower()
    if "<!doctype" in lowered or "<!entity" in lowered:
        raise _bad_logo("The SVG contains a DOCTYPE or ENTITY declaration, which is not allowed.")
    return text


def _svg_length(value: str | None) -> float | None:
    if value is None:
        return None
    match = _LENGTH_RE.fullmatch(value)
    return float(match.group(1)) if match else None


def _svg_size(data: bytes) -> tuple[int, int]:
    text = _decode_svg(data)
    parser = ET.XMLParser(encoding="utf-8")
    try:
        root = ET.fromstring(text.encode("utf-8"), parser=parser)
    except ET.ParseError:
        raise _bad_logo("The SVG is not well-formed XML.") from None
    if _local(root.tag) != "svg":
        raise _bad_logo("The file is not an SVG image: its root element is not <svg>.")
    for element in root.iter():
        if not isinstance(element.tag, str):
            continue
        tag = _local(element.tag)
        if tag in ("script", "foreignobject"):
            raise _bad_logo(f"The SVG contains a <{tag}> element, which is not allowed.")
        for attr, value in element.attrib.items():
            name = _local(attr)
            if name.startswith("on"):
                raise _bad_logo(f"The SVG contains an event attribute ({name}), which is not allowed.")
            if name == "href":
                target = value.strip().lower()
                if not (target.startswith("#") or target.startswith("data:image/")):
                    raise _bad_logo("The SVG links to an external resource, which is not allowed.")
    width = _svg_length(root.get("width"))
    height = _svg_length(root.get("height"))
    if width is None or height is None:
        box = (root.get("viewBox") or "").replace(",", " ").split()
        try:
            if len(box) != 4:
                raise ValueError
            width, height = float(box[2]), float(box[3])
        except ValueError:
            raise _bad_logo("The SVG has no usable width and height or viewBox.") from None
    return round(width), round(height)


def check_logo(data: bytes, mime: str) -> tuple[str, int, int]:
    """Validate a PNG or SVG logo and return ``(mime, width, height)``; raise ``BAD_LOGO`` if unsafe."""
    kind = (mime or "").split(";", 1)[0].strip().lower()
    if not data:
        raise _bad_logo("The logo file is empty.")
    if len(data) > MAX_LOGO_BYTES:
        raise _bad_logo(f"The logo is {len(data) // 1024} KB; the limit is {MAX_LOGO_BYTES // 1024} KB.")
    if kind == PNG_MIME:
        width, height = _png_size(data)
    elif kind in (SVG_MIME, "image/svg"):
        kind = SVG_MIME
        width, height = _svg_size(data)
    else:
        raise _bad_logo("The logo must be a PNG or SVG image.")
    _check_side(width, height)
    return kind, width, height
