"""Command line entry point: `python -m aegis serve`, `migrate`, `demo reset`, `migration sample`
and `technician create` / `technician reset-code`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date

from sqlalchemy.exc import OperationalError

from aegis.config import Settings, load_settings


def _serve(settings: Settings, host: str | None, port: int | None) -> int:
    import uvicorn

    from aegis.app import create_app

    settings.require_database_url()
    app = create_app(settings)
    uvicorn.run(app, host=host or settings.host, port=port or settings.port)
    return 0


def _migrate(settings: Settings) -> int:
    from aegis.db import upgrade_head

    url = settings.require_database_url()
    upgrade_head(url)
    print("Database is up to date.")
    return 0


def _iso_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not a date; use YYYY-MM-DD.") from exc


def _demo_reset(settings: Settings, seed: int, anchor: date | None) -> int:
    from aegis.demo.reset import DemoOnlyError, reset

    try:
        reset(settings, seed, anchor)
    except DemoOnlyError as exc:
        print(f"aegis: {exc.code}: {exc}", file=sys.stderr)
        return 2
    return 0


def _migration_sample(directory: str, seed: int, with_errors: bool) -> int:
    from aegis.migration.samples import write_sample

    paths = write_sample(directory, seed, with_errors)
    print(f"Wrote {len(paths)} Timeslips sample files to {directory}.")
    return 0


def _desktop(short_name: str, edition: str, open_browser: bool) -> int:
    from aegis.desktop.launcher import run
    from aegis.desktop.paths import LauncherError

    try:
        return run(short_name, edition, open_browser)
    except LauncherError as exc:
        print(f"aegis: {exc}", file=sys.stderr)
        return 1


def _technician_passphrase() -> str | None:
    """AEGIS_TECH_PASSPHRASE for scripted installs, else asked twice; None when the two differ."""
    import getpass
    import os

    scripted = os.environ.get("AEGIS_TECH_PASSPHRASE")
    if scripted:
        return scripted
    first = getpass.getpass("Technician passphrase (at least 14 characters): ")
    second = getpass.getpass("Type the passphrase again: ")
    return first if first == second else None


def _technician(settings: Settings, args: argparse.Namespace) -> int:
    from uuid import UUID

    from aegis.db import make_engine
    from aegis.errors import AegisError
    from aegis.technician.accounts import create_account, reset_code, single_firm
    from aegis.tenancy import firm_session

    try:
        firm_hint = None if args.firm_id is None else UUID(args.firm_id)
    except ValueError:
        print(f"aegis: {args.firm_id!r} is not a firm id.", file=sys.stderr)
        return 2
    engine = make_engine(settings.require_database_url())
    try:
        firm_id = single_firm(engine, firm_hint)
        if args.technician_command == "create":
            passphrase = _technician_passphrase()
            if passphrase is None:
                print("aegis: the two passphrases are not the same.", file=sys.stderr)
                return 2
            with firm_session(engine, firm_id, None) as session:
                credentials = create_account(
                    session, firm_id, args.username, args.name, passphrase, secret_key=settings.secret_key
                )
            print(f"Technician account {args.username!r} created.")
        else:
            with firm_session(engine, firm_id, None) as session:
                credentials = reset_code(session, firm_id, args.username, secret_key=settings.secret_key)
            print(f"New authenticator code issued for {args.username!r}; the old one no longer works.")
    except AegisError as exc:
        print(f"aegis: {exc.code}: {exc.message}", file=sys.stderr)
        return 2
    finally:
        engine.dispose()
    print("Add it to an authenticator app now; it is shown only this once.")
    print(f"otpauth URI: {credentials.otpauth_uri}")
    print(f"Secret: {credentials.totp_secret}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aegis", description="Aegis Practice OS server.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the web server.")
    serve.add_argument("--host", default=None, help="Address to listen on (default from settings).")
    serve.add_argument("--port", type=int, default=None, help="Port to listen on (default from settings).")
    commands.add_parser("migrate", help="Apply all database migrations.")
    demo = commands.add_parser("demo", help="Demo edition commands.")
    demo_commands = demo.add_subparsers(dest="demo_command", required=True)
    demo_reset = demo_commands.add_parser("reset", help="Rebuild the database with fresh demo data.")
    demo_reset.add_argument("--seed", type=int, default=2026, help="Generator seed (default 2026).")
    demo_reset.add_argument(
        "--anchor", type=_iso_date, default=None, help="Anchor date YYYY-MM-DD (default today, New York)."
    )
    migration = commands.add_parser("migration", help="Timeslips migration commands.")
    migration_commands = migration.add_subparsers(dest="migration_command", required=True)
    sample = migration_commands.add_parser("sample", help="Write synthetic Timeslips export files.")
    sample.add_argument("directory", help="Folder to write the CSV files into.")
    sample.add_argument("--seed", type=int, default=2026, help="Generator seed (default 2026).")
    sample.add_argument("--with-errors", action="store_true", help="Add a few documented bad rows.")
    desktop = commands.add_parser("desktop", help="Run the desktop app with its bundled PostgreSQL.")
    desktop.add_argument("--short-name", default="AegisDemo", help="Folder name for the app data.")
    desktop.add_argument("--edition", choices=("demo", "live"), default="demo", help="Edition to run.")
    desktop.add_argument("--no-browser", action="store_true", help="Do not open the browser.")
    technician = commands.add_parser("technician", help="Technician (implementer) account commands.")
    technician_commands = technician.add_subparsers(dest="technician_command", required=True)
    tech_create = technician_commands.add_parser("create", help="Create a technician account.")
    tech_create.add_argument("--username", required=True, help="Sign-in name.")
    tech_create.add_argument("--name", required=True, help="Display name.")
    tech_reset = technician_commands.add_parser("reset-code", help="Issue a new authenticator secret.")
    tech_reset.add_argument("--username", required=True, help="Sign-in name.")
    for tech_parser in (tech_create, tech_reset):
        tech_parser.add_argument(
            "--firm-id", default=None, help="Firm id (needed only when the database has several firms)."
        )
    args = parser.parse_args(argv)

    if args.command == "desktop":
        return _desktop(args.short_name, args.edition, not args.no_browser)
    if args.command == "migration":
        return _migration_sample(args.directory, args.seed, args.with_errors)

    try:
        settings = load_settings()
        if args.command == "serve":
            return _serve(settings, args.host, args.port)
        if args.command == "demo":
            return _demo_reset(settings, args.seed, args.anchor)
        if args.command == "technician":
            return _technician(settings, args)
        return _migrate(settings)
    except OperationalError as exc:
        print(f"aegis: could not connect to the database: {exc.orig}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"aegis: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
