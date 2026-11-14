"""Application settings loaded from environment variables and an optional config.toml.

Environment variables always win over values in config.toml.

``secret_key`` (AEGIS_SECRET_KEY) signs the session cookie. When it is not set, a random key is
generated once per process: fine for the demo edition, but every restart signs everyone out.
Production must set AEGIS_SECRET_KEY to a long random value.
"""

from __future__ import annotations

import os
import secrets
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

APP_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = APP_ROOT / "config.toml"

MISSING_DATABASE_URL = (
    "Set AEGIS_DATABASE_URL to a PostgreSQL URL, for example "
    "postgresql+psycopg://aegis:aegis@localhost:5432/aegis. See docs/dev-setup.md."
)

ENVIRONMENTS = ("development", "test", "production")
EDITIONS = ("demo", "production")

ENV_VARS: dict[str, str] = {
    "database_url": "AEGIS_DATABASE_URL",
    "test_database_url": "AEGIS_TEST_DATABASE_URL",
    "host": "AEGIS_HOST",
    "port": "AEGIS_PORT",
    "default_firm_timezone": "AEGIS_DEFAULT_FIRM_TIMEZONE",
    "environment": "AEGIS_ENVIRONMENT",
    "edition": "AEGIS_EDITION",
    "secret_key": "AEGIS_SECRET_KEY",
}

# Generated once per process when AEGIS_SECRET_KEY is unset (demo only; production must set it).
_PROCESS_SECRET_KEY = secrets.token_urlsafe(32)


class ConfigError(ValueError):
    """Raised when a setting is missing or has a value Aegis cannot use."""


@dataclass(frozen=True)
class Settings:
    database_url: str | None = None
    test_database_url: str | None = None
    host: str = "127.0.0.1"
    port: int = 8700
    default_firm_timezone: str = "America/New_York"
    environment: str = "development"
    edition: str = "demo"
    secret_key: str = field(default=_PROCESS_SECRET_KEY, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.secret_key, str) or not self.secret_key:
            raise ConfigError("AEGIS_SECRET_KEY must not be empty.")
        if not isinstance(self.port, int) or isinstance(self.port, bool) or not 1 <= self.port <= 65535:
            raise ConfigError(f"AEGIS_PORT must be a whole number from 1 to 65535, not {self.port!r}.")
        if not self.host:
            raise ConfigError("AEGIS_HOST must not be empty.")
        try:
            ZoneInfo(self.default_firm_timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ConfigError(
                f"AEGIS_DEFAULT_FIRM_TIMEZONE {self.default_firm_timezone!r} is not a known time zone. "
                "Use an IANA name such as America/New_York."
            ) from exc
        if self.environment not in ENVIRONMENTS:
            raise ConfigError(
                "AEGIS_ENVIRONMENT must be 'development', 'test' or 'production', "
                f"not {self.environment!r}."
            )
        if self.edition not in EDITIONS:
            raise ConfigError(f"AEGIS_EDITION must be 'demo' or 'production', not {self.edition!r}.")

    @property
    def is_demo(self) -> bool:
        return self.edition == "demo"

    def require_database_url(self) -> str:
        """Return the database URL, or raise a ConfigError explaining how to set it."""
        if not self.database_url:
            raise ConfigError(MISSING_DATABASE_URL)
        return self.database_url


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Could not read {path}: {exc}") from exc
    known = {field.name for field in fields(Settings)}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError(f"Unknown setting(s) in {path}: {', '.join(unknown)}.")
    return dict(data)


def load_settings(
    environ: Mapping[str, str] | None = None,
    config_path: Path | str | None = None,
) -> Settings:
    """Build Settings from config.toml (if present) and environment variables (which win)."""
    env = os.environ if environ is None else environ
    explicit = config_path if config_path is not None else env.get("AEGIS_CONFIG") or None
    path = Path(explicit) if explicit is not None else DEFAULT_CONFIG_PATH

    values: dict[str, Any] = {}
    if path.is_file():
        values.update(_read_toml(path))
    elif explicit is not None:
        raise ConfigError(f"Config file {path} does not exist.")

    for name, var in ENV_VARS.items():
        raw = env.get(var)
        if raw is not None and raw.strip() != "":
            values[name] = raw.strip()

    port = values.get("port")
    if isinstance(port, str):
        try:
            values["port"] = int(port)
        except ValueError as exc:
            raise ConfigError(
                f"AEGIS_PORT must be a whole number from 1 to 65535, not {port!r}."
            ) from exc

    return Settings(**values)
