"""Where the desktop launcher keeps its files, and the per-user config.json."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR_ENV = "AEGIS_DESKTOP_DATA_DIR"
PG_BIN_ENV = "AEGIS_PG_BIN"
DEFAULT_SHORT_NAME = "AegisDemo"

CONFIG_KEYS = ("superuser_password", "secret_key", "port", "edition", "app_name")


class LauncherError(Exception):
    """A launcher step failed; the message says what to do or where to look."""


@dataclass(frozen=True)
class AppPaths:
    install_dir: Path
    data_dir: Path
    pgdata: Path
    logs: Path
    config_file: Path
    pg_bin: Path

    @property
    def lock_file(self) -> Path:
        return self.data_dir / "launcher.lock"

    @property
    def pg_log(self) -> Path:
        return self.logs / "postgres.log"

    def pg_tool(self, name: str) -> str:
        """Full path of a PostgreSQL command line tool (adds .exe on Windows)."""
        suffix = ".exe" if os.name == "nt" else ""
        return str(self.pg_bin / f"{name}{suffix}")


def _install_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def _base_data_dir(environ: Mapping[str, str]) -> Path:
    if os.name == "nt":
        root = environ.get("LOCALAPPDATA")
        return Path(root) if root else Path.home() / "AppData" / "Local"
    root = environ.get("XDG_DATA_HOME")
    return Path(root) if root else Path.home() / ".local" / "share"


def build_paths(short_name: str, environ: Mapping[str, str] | None = None) -> AppPaths:
    env = os.environ if environ is None else environ
    if not short_name or any(ch in short_name for ch in '/\\:*?"<>|') or short_name in (".", ".."):
        raise LauncherError(f"The short name {short_name!r} cannot be used as a folder name.")
    override = env.get(DATA_DIR_ENV)
    data_dir = Path(override) if override else _base_data_dir(env) / short_name
    install_dir = _install_dir()
    if getattr(sys, "frozen", False):
        pg_bin = install_dir / "pgsql" / "bin"
    else:
        configured = env.get(PG_BIN_ENV)
        pg_bin = Path(configured) if configured else install_dir / "pgsql" / "bin"
    return AppPaths(
        install_dir=install_dir,
        data_dir=data_dir,
        pgdata=data_dir / "pgdata",
        logs=data_dir / "logs",
        config_file=data_dir / "config.json",
        pg_bin=pg_bin,
    )


def read_config(paths: AppPaths) -> dict[str, Any]:
    """Read config.json; an absent file gives an empty dict."""
    try:
        text = paths.config_file.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LauncherError(f"{paths.config_file} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise LauncherError(f"{paths.config_file} must hold a JSON object.")
    return data


def write_config(paths: AppPaths, config: dict[str, Any]) -> None:
    """Write config.json atomically, readable only by the current user where the OS allows."""
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    tmp = paths.config_file.with_suffix(".json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, sort_keys=True)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, paths.config_file)
