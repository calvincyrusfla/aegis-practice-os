"""Frozen entry point: starts the desktop launcher with the firm's name and edition baked in."""

from __future__ import annotations

import json
import sys
from pathlib import Path


def _build_info() -> dict[str, str]:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    info: dict[str, str] = json.loads((base / "_build_info.json").read_text(encoding="utf-8"))
    return info


def main() -> int:
    from aegis.desktop.launcher import run

    info = _build_info()
    return int(run(short_name=info["short_name"], edition=info["edition"]) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
