"""Tests for the pure branding helpers in aegis.branding.theme."""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path

import pytest

from aegis.branding import theme
from aegis.errors import AegisError

TOKENS_CSS = Path(__file__).resolve().parents[1] / "aegis" / "web" / "static" / "css" / "tokens.css"


def _root_tokens() -> dict[str, str]:
    """The light-theme :root custom properties of tokens.css, with var() references resolved."""
    text = TOKENS_CSS.read_text(encoding="utf-8")
    block = text.split(":root {", 1)[1].split("}", 1)[0]
    raw = dict(re.findall(r"(--[a-z0-9-]+):\s*([^;]+);", block))

    def resolve(value: str) -> str:
        match = re.fullmatch(r"var\((--[a-z0-9-]+)\)", value.strip())
        return resolve(raw[match.group(1)]) if match else value.strip().upper()

    return {name: resolve(value) for name, value in raw.items()}


def _png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IEND", b"")


CLEAN_SVG = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="200" height="100" viewBox="0 0 200 100">'
    '<defs><linearGradient id="g"><stop offset="0" stop-color="#1E3A5F"/></linearGradient></defs>'
    '<rect width="200" height="100" fill="url(#g)"/><use xlink:href="#g"/>'
    '<image href="data:image/png;base64,AAAA" width="10" height="10"/>'
    "</svg>"
)


# ---------------------------------------------------------------- colours


def test_parse_hex() -> None:
    assert theme.parse_hex("#1E3A5F") == (30, 58, 95)
    assert theme.parse_hex("#c8a464") == (200, 164, 100)


@pytest.mark.parametrize("value", ["1E3A5F", "#FFF", "#GGGGGG", "#1E3A5F ", "", "red", "#1E3A5F00"])
def test_parse_hex_rejects(value: str) -> None:
    with pytest.raises(AegisError) as info:
        theme.parse_hex(value)
    assert info.value.code == "BAD_COLOR"


def test_contrast_black_white_is_21() -> None:
    assert theme.contrast_ratio("#000000", "#FFFFFF") == pytest.approx(21.0)
    assert theme.contrast_ratio("#FFFFFF", "#000000") == pytest.approx(21.0)
    assert theme.contrast_ratio("#777777", "#777777") == pytest.approx(1.0)


def test_known_wcag_examples() -> None:
    # Widely quoted WCAG reference values.
    assert theme.contrast_ratio("#767676", "#FFFFFF") == pytest.approx(4.54, abs=0.01)
    assert theme.contrast_ratio("#777777", "#FFFFFF") == pytest.approx(4.48, abs=0.01)
    assert theme.contrast_ratio("#0000FF", "#FFFFFF") == pytest.approx(8.59, abs=0.01)
    assert theme.contrast_ratio("#FF0000", "#FFFFFF") == pytest.approx(4.0, abs=0.01)
    assert theme.relative_luminance("#FFFFFF") == pytest.approx(1.0)
    assert theme.relative_luminance("#000000") == pytest.approx(0.0)


def test_readable_on() -> None:
    assert theme.readable_on("#1E3A5F") == "#FFFFFF"
    assert theme.readable_on("#000000") == "#FFFFFF"
    assert theme.readable_on("#C8A464") == "#0F1E36"
    assert theme.readable_on("#FFFFFF") == "#0F1E36"


def test_check_pair_defaults_clean() -> None:
    assert theme.check_pair(theme.DEFAULT_PRIMARY, theme.DEFAULT_ACCENT) == []


def test_check_pair_low_text_contrast() -> None:
    # Mid grey: neither white nor navy text reaches 4.5:1.
    warnings = theme.check_pair("#1E3A5F", "#808080")
    assert len(warnings) == 1
    assert "accent" in warnings[0]


def test_check_pair_too_similar() -> None:
    warnings = theme.check_pair("#1E3A5F", "#1F3B60")
    assert any("too similar" in w for w in warnings)


def test_check_pair_bad_colour() -> None:
    with pytest.raises(AegisError) as info:
        theme.check_pair("navy", "#C8A464")
    assert info.value.code == "BAD_COLOR"


# ---------------------------------------------------------------- tokens


def test_default_tokens_match_tokens_css() -> None:
    css = _root_tokens()
    tokens = theme.theme_tokens()
    compared = [name for name in tokens if name in css]
    for required in ("--color-primary", "--color-primary-ink", "--color-gold-fill", "--color-gold-fill-ink",
                     "--color-bar", "--color-bar-ink", "--color-nav", "--color-nav-active"):
        assert required in compared
    for name in compared:
        assert tokens[name] == css[name], name


def test_shades_derived_in_hsl() -> None:
    tokens = theme.theme_tokens("#808080", "#C8A464")
    # Grey #808080 has lightness 50.2%; 8 and 14 points darker.
    assert tokens["--color-primary-hover"] == "#6C6C6C"
    assert tokens["--color-primary-active"] == "#5C5C5C"
    assert theme.relative_luminance(tokens["--color-gold-fill-hover"]) < theme.relative_luminance("#C8A464")
    assert theme.relative_luminance(tokens["--color-gold-fill-active"]) < theme.relative_luminance(
        tokens["--color-gold-fill-hover"]
    )


def test_custom_tokens() -> None:
    tokens = theme.theme_tokens("#f0e0d0", "#2d6a4f")
    assert tokens["--color-primary"] == "#F0E0D0"
    assert tokens["--color-primary-ink"] == "#0F1E36"
    assert tokens["--color-gold-fill-ink"] == "#FFFFFF"
    assert tokens["--color-bar"] != "#0F1E36"


def test_css_for() -> None:
    css = theme.css_for({"--color-primary": "#1e3a5f", "--color-bar": "#0F1E36"})
    assert css == ":root{--color-primary:#1E3A5F;--color-bar:#0F1E36;}"


def test_css_for_refuses_injection() -> None:
    with pytest.raises(AegisError):
        theme.css_for({"--color-primary": "#1E3A5F;}body{display:none"})
    with pytest.raises(AegisError):
        theme.css_for({"--x}body{": "#1E3A5F"})


# ---------------------------------------------------------------- PNG logos


def test_png_header_parsed() -> None:
    assert theme.check_logo(_png(256, 128), "image/png") == ("image/png", 256, 128)


@pytest.mark.parametrize("size", [(63, 100), (100, 63), (2049, 100), (100, 2049)])
def test_png_size_limits(size: tuple[int, int]) -> None:
    with pytest.raises(AegisError) as info:
        theme.check_logo(_png(*size), "image/png")
    assert info.value.code == "BAD_LOGO"


def test_png_too_large() -> None:
    data = _png(256, 256) + b"\x00" * (512 * 1024)
    with pytest.raises(AegisError) as info:
        theme.check_logo(data, "image/png")
    assert "KB" in info.value.message


@pytest.mark.parametrize(
    "data", [b"not a png at all, just text bytes here", b"\x89PNG\r\n\x1a\n" + b"\x00" * 30]
)
def test_png_garbage(data: bytes) -> None:
    with pytest.raises(AegisError) as info:
        theme.check_logo(data, "image/png")
    assert info.value.code == "BAD_LOGO"


def test_unknown_mime() -> None:
    with pytest.raises(AegisError) as info:
        theme.check_logo(_png(256, 256), "image/gif")
    assert info.value.code == "BAD_LOGO"


# ---------------------------------------------------------------- SVG logos


def test_clean_svg_accepted() -> None:
    assert theme.check_logo(CLEAN_SVG.encode("utf-8"), "image/svg+xml") == ("image/svg+xml", 200, 100)


def test_svg_size_from_viewbox() -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 300 150"><rect/></svg>'
    assert theme.check_logo(svg, "image/svg+xml") == ("image/svg+xml", 300, 150)


def test_svg_with_bom_accepted() -> None:
    svg = b"\xef\xbb\xbf" + CLEAN_SVG.encode("utf-8")
    assert theme.check_logo(svg, "image/svg+xml")[0] == "image/svg+xml"


_SVG_OPEN = (
    '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
    'width="100" height="100">'
)

UNSAFE_SVGS = {
    "doctype": '<!DOCTYPE svg [<!ENTITY a "x">]>' + _SVG_OPEN + "<text>&a;</text></svg>",
    "entity": _SVG_OPEN + "</svg><!ENTITY a 'x'>",
    "doctype-lower": '<!doctype svg SYSTEM "http://example.test/x.dtd">' + _SVG_OPEN + "</svg>",
    "script": _SVG_OPEN + "<script>alert(1)</script></svg>",
    "script-upper": _SVG_OPEN + "<SCRIPT>alert(1)</SCRIPT></svg>",
    "foreignobject": _SVG_OPEN + "<foreignObject><div/></foreignObject></svg>",
    "onload": _SVG_OPEN.replace("<svg ", '<svg onload="alert(1)" ') + "</svg>",
    "onclick-child": _SVG_OPEN + '<rect onClick="x()"/></svg>',
    "href-http": _SVG_OPEN + '<image href="http://example.test/a.png"/></svg>',
    "xlink-href": _SVG_OPEN + '<use xlink:href="https://example.test/a.svg#x"/></svg>',
    "href-javascript": _SVG_OPEN + '<a href="javascript:alert(1)"><rect/></a></svg>',
    "href-data-html": _SVG_OPEN + '<a href="data:text/html,hi"><rect/></a></svg>',
    "not-svg-root": '<html xmlns="http://www.w3.org/1999/xhtml"></html>',
    "malformed": _SVG_OPEN + "<rect>",
}


@pytest.mark.parametrize("name", sorted(UNSAFE_SVGS))
def test_unsafe_svg_refused(name: str) -> None:
    with pytest.raises(AegisError) as info:
        theme.check_logo(UNSAFE_SVGS[name].encode("utf-8"), "image/svg+xml")
    assert info.value.code == "BAD_LOGO"
    assert info.value.message


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le"])
def test_wide_encodings_refused(encoding: str) -> None:
    # A DOCTYPE in UTF-16/32 would slip past a byte scan, so anything not UTF-8 is refused.
    svg = f'<?xml version="1.0" encoding="{encoding.upper()}"?>' + UNSAFE_SVGS["doctype"]
    with pytest.raises(AegisError) as info:
        theme.check_logo(svg.encode(encoding), "image/svg+xml")
    assert info.value.code == "BAD_LOGO"
    # Also without the XML declaration.
    with pytest.raises(AegisError):
        theme.check_logo(UNSAFE_SVGS["doctype"].encode(encoding), "image/svg+xml")


def test_declared_non_utf8_encoding_refused() -> None:
    svg = '<?xml version="1.0" encoding="ISO-8859-1"?>' + CLEAN_SVG.split("?>", 1)[1]
    with pytest.raises(AegisError) as info:
        theme.check_logo(svg.encode("latin-1"), "image/svg+xml")
    assert info.value.code == "BAD_LOGO"


def test_svg_too_small_refused() -> None:
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>'
    with pytest.raises(AegisError) as info:
        theme.check_logo(svg, "image/svg+xml")
    assert "px" in info.value.message
