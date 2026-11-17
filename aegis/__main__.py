"""Command line entry point: `python -m aegis serve`, `migrate`, `demo reset` and `migration sample`."""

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
        return _migrate(settings)
    except OperationalError as exc:
        print(f"aegis: could not connect to the database: {exc.orig}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"aegis: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
