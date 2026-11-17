"""Frozen entry point: starts the desktop launcher with the firm's name and edition baked in."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _base_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


def _build_info() -> dict[str, str]:
    info: dict[str, str] = json.loads((_base_dir() / "_build_info.json").read_text(encoding="utf-8"))
    return info


def _branding_file() -> str | None:
    """Path of the bundled branding/firm.json, or None when the build did not include one."""
    path = _base_dir() / "branding" / "firm.json"
    return str(path) if path.is_file() else None


def main() -> int:
    from aegis.desktop.launcher import run

    info = _build_info()
    return int(
        run(
            short_name=info["short_name"],
            edition=info["edition"],
            open_browser="--no-browser" not in sys.argv[1:],
            branding_file=_branding_file(),
        )
        or 0
    )


if __name__ == "__main__":
    raise SystemExit(main())
