"""Command line entry point: `python -m aegis serve` and `python -m aegis migrate`."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m aegis", description="Aegis Practice OS server.")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Run the web server.")
    serve.add_argument("--host", default=None, help="Address to listen on (default from settings).")
    serve.add_argument("--port", type=int, default=None, help="Port to listen on (default from settings).")
    commands.add_parser("migrate", help="Apply all database migrations.")
    args = parser.parse_args(argv)

    try:
        settings = load_settings()
        if args.command == "serve":
            return _serve(settings, args.host, args.port)
        return _migrate(settings)
    except OperationalError as exc:
        print(f"aegis: could not connect to the database: {exc.orig}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"aegis: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
