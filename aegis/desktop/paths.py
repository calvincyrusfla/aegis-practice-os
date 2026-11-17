"""Where the desktop launcher keeps its files, and the per-user config.json."""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DATA_DIR_ENV = "AEGIS_DESKTOP_DATA_DIR"
PG_BIN_ENV = "AEGIS_PG_BIN"
DEFAULT_SHORT_NAME = "AegisDemo"

CONFIG_KEYS = ("superuser_password", "secret_key", "port", "edition", "app_name")
ICACLS_TIMEOUT = 60

_log = logging.getLogger(__name__)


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


def _icacls_grant_args(data_dir: Path, environ: Mapping[str, str]) -> list[str] | None:
    """The icacls command that gives the current user full control of ``data_dir``."""
    user = environ.get("USERNAME")
    if not user:
        return None
    domain = environ.get("USERDOMAIN")
    account = f"{domain}\\{user}" if domain else user
    return ["icacls", str(data_dir), "/grant", f"{account}:(OI)(CI)F", "/T", "/Q"]


def grant_user_full_control(data_dir: Path, environ: Mapping[str, str] | None = None) -> None:
    """On Windows, give the current user explicit full control of the data folder.

    pg_ctl starts postgres with a restricted token that has lost the Administrators group, so a
    folder whose ACL only grants Administrators would not be writable. Never fails the launch.
    """
    if os.name != "nt":
        return
    args = _icacls_grant_args(data_dir, os.environ if environ is None else environ)
    if args is None:
        _log.warning("USERNAME is not set; not granting access to %s.", data_dir)
        return
    try:
        done = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=ICACLS_TIMEOUT,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError:
        _log.warning("icacls was not found; could not grant access to %s.", data_dir)
        return
    except subprocess.TimeoutExpired:
        _log.warning("icacls timed out granting access to %s.", data_dir)
        return
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        _log.warning("icacls could not grant access to %s: %s", data_dir, detail)


def ensure_data_dirs(paths: AppPaths) -> None:
    """Create the data folder, pgdata and logs; on Windows give the current user full control."""
    for folder in (paths.data_dir, paths.pgdata, paths.logs):
        folder.mkdir(parents=True, exist_ok=True)
    grant_user_full_control(paths.data_dir)


def write_config(paths: AppPaths, config: dict[str, Any]) -> None:
    """Write config.json atomically, readable only by the current user where the OS allows."""
    ensure_data_dirs(paths)
    tmp = paths.config_file.with_suffix(".json.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, sort_keys=True)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, paths.config_file)
