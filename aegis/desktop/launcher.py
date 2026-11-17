"""The desktop launcher: first-run setup, PostgreSQL, migrations, app server and browser.

Standard library plus the app's own dependencies only, so it can run frozen by PyInstaller.
Only 127.0.0.1 is ever bound.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import threading
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from aegis.desktop import postgres
from aegis.desktop.paths import (
    DATA_DIR_ENV,
    DEFAULT_SHORT_NAME,
    AppPaths,
    LauncherError,
    build_paths,
    read_config,
    write_config,
)

DATABASE_NAME = "aegis"
EDITIONS = ("demo", "live")
LOCK_STALE_SECONDS = 120.0
SERVER_START_TIMEOUT = 60.0
SETUP_TOKEN_ENV = "AEGIS_SETUP_TOKEN"
BRANDING_FILE_ENV = "AEGIS_BRANDING_FILE"
SETUP_DONE_FILE = "setup_done"


def settings_edition(edition: str) -> str:
    """Map the installer edition (demo|live) to the Settings edition (demo|production)."""
    if edition not in EDITIONS:
        raise LauncherError(f"The edition must be 'demo' or 'live', not {edition!r}.")
    return "demo" if edition == "demo" else "production"


# ---- single-instance lock -------------------------------------------------------------------


def _port_answers(port: int) -> bool:
    try:
        with socket.create_connection((postgres.HOST, port), timeout=1.0):
            return True
    except OSError:
        return False


def _read_lock(paths: AppPaths) -> dict[str, Any] | None:
    try:
        data = json.loads(paths.lock_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def acquire_lock(paths: AppPaths, wait: float = LOCK_STALE_SECONDS) -> int | None:
    """Take the single-instance lock.

    Returns None when this process now holds the lock, or the port of the app that already runs.
    """
    paths.data_dir.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        try:
            fd = os.open(paths.lock_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            held = _read_lock(paths)
            port = held.get("port") if held else None
            if isinstance(port, int) and port > 0:
                if _port_answers(port):
                    return port
            elif time.monotonic() < deadline:
                time.sleep(0.25)  # another launch is still starting up
                continue
            paths.lock_file.unlink(missing_ok=True)  # stale: nothing answers on its port
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "port": 0}, handle)
        return None


def update_lock(paths: AppPaths, port: int) -> None:
    tmp = paths.lock_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({"pid": os.getpid(), "port": port}), encoding="utf-8")
    os.replace(tmp, paths.lock_file)


def release_lock(paths: AppPaths) -> None:
    held = _read_lock(paths)
    if held is not None and held.get("pid") == os.getpid():
        paths.lock_file.unlink(missing_ok=True)


# ---- setup and run --------------------------------------------------------------------------


@dataclass
class DesktopApp:
    """A running desktop app: PostgreSQL plus the web server."""

    paths: AppPaths
    port: int
    pg_port: int
    first_run: bool
    setup_token: str | None = field(default=None, repr=False)
    _server: Any = field(default=None, repr=False)
    _thread: threading.Thread | None = field(default=None, repr=False)

    @property
    def url(self) -> str:
        return f"http://{postgres.HOST}:{self.port}/"

    @property
    def open_url(self) -> str:
        """Where the browser goes: the setup page while setup is not complete, else the app."""
        return setup_url(self.port, self.setup_token)

    def wait(self) -> None:
        """Block until the server stops (or Ctrl+C raises KeyboardInterrupt)."""
        while self._thread is not None and self._thread.is_alive():
            self._thread.join(0.5)

    def stop(self) -> None:
        """Stop the web server, then PostgreSQL. Safe to call twice."""
        try:
            if self._server is not None:
                self._server.should_exit = True
            if self._thread is not None:
                self._thread.join(30)
        finally:
            self._server = None
            self._thread = None
            postgres.stop(self.paths, "fast")


def setup_url(port: int, token: str | None) -> str:
    base = f"http://{postgres.HOST}:{port}/"
    return f"{base}setup/#{token}" if token else base


def prepare_setup(
    paths: AppPaths, config: dict[str, Any], first_run: bool, branding_file: Path | str | None = None
) -> str | None:
    """Manage the one-time setup token and the environment the setup routes read.

    Changes ``config`` in place (the caller writes it). Returns the token while setup is not
    complete, otherwise None. Sets the environment variables before the web server starts.
    """
    done_file = paths.data_dir / SETUP_DONE_FILE
    if first_run:
        done_file.unlink(missing_ok=True)  # a marker left by an earlier install does not count
        if not config.get("setup_token"):
            config["setup_token"] = secrets.token_urlsafe(32)
    elif done_file.exists():
        config.pop("setup_token", None)
        done_file.unlink(missing_ok=True)
    token = config.get("setup_token")
    token = token if isinstance(token, str) and token else None

    os.environ[DATA_DIR_ENV] = str(paths.data_dir)
    if token:
        os.environ[SETUP_TOKEN_ENV] = token
    else:
        os.environ.pop(SETUP_TOKEN_ENV, None)
    if branding_file is not None and Path(branding_file).is_file():
        os.environ[BRANDING_FILE_ENV] = str(branding_file)
    else:
        os.environ.pop(BRANDING_FILE_ENV, None)
    return token


def _first_run_setup(paths: AppPaths, edition: str, app_name: str) -> dict[str, Any]:
    if paths.pgdata.exists():
        shutil.rmtree(paths.pgdata)  # left over from a setup that did not finish
    config: dict[str, Any] = {
        "superuser_password": secrets.token_urlsafe(24),
        "secret_key": secrets.token_urlsafe(48),
        "port": 0,
        "edition": edition,
        "app_name": app_name,
        "initialized": False,
    }
    write_config(paths, config)
    postgres.initdb(paths, config["superuser_password"])
    return config


def start_services(
    paths: AppPaths,
    edition: str,
    app_name: str | None = None,
    branding_file: Path | str | None = None,
) -> DesktopApp:
    """Do first-run setup if needed, start PostgreSQL, migrate, and start the web server."""
    from aegis.config import Settings
    from aegis.db import upgrade_head

    settings_edition(edition)  # validates
    config = read_config(paths)
    first_run = not config.get("initialized") or not (paths.pgdata / "PG_VERSION").is_file()
    if first_run:
        config = _first_run_setup(paths, edition, app_name or paths.data_dir.name)

    password: str = config["superuser_password"]
    if postgres.status(paths):
        pg_port = postgres.running_port(paths) or postgres.free_port()
    else:
        pg_port = postgres.free_port()
        postgres.start(paths, pg_port)
    try:
        postgres.wait_ready(paths, pg_port)
        admin_url = postgres.database_url(password, pg_port, "postgres")
        postgres.create_database(admin_url, DATABASE_NAME)
        url = postgres.database_url(password, pg_port, DATABASE_NAME)

        app_port = postgres.free_port()
        settings = Settings(
            database_url=url,
            host=postgres.HOST,
            port=app_port,
            environment="development",
            edition=settings_edition(edition),
            secret_key=config["secret_key"],
        )
        upgrade_head(url)
        if first_run and edition == "demo":
            from aegis.demo.reset import reset

            reset(settings)
        if first_run:
            config["initialized"] = True
        token = prepare_setup(paths, config, first_run, branding_file)
        config["port"] = app_port
        write_config(paths, config)

        app = DesktopApp(
            paths=paths, port=app_port, pg_port=pg_port, first_run=first_run, setup_token=token
        )
        _start_server(app, settings)
    except BaseException:
        postgres.stop(paths, "fast")
        raise
    return app


def _start_server(app: DesktopApp, settings: Any) -> None:
    import uvicorn

    from aegis.app import create_app

    config = uvicorn.Config(
        create_app(settings), host=postgres.HOST, port=app.port, log_config=None, access_log=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="aegis-server", daemon=True)
    thread.start()
    deadline = time.monotonic() + SERVER_START_TIMEOUT
    while not server.started:
        if not thread.is_alive():
            raise LauncherError("The Aegis web server stopped while starting. See the log folder.")
        if time.monotonic() >= deadline:
            server.should_exit = True
            raise LauncherError("The Aegis web server did not start in time.")
        time.sleep(0.1)
    app._server = server
    app._thread = thread


def run(
    short_name: str = DEFAULT_SHORT_NAME,
    edition: str = "demo",
    open_browser: bool = True,
    branding_file: Path | str | None = None,
) -> int:
    """Run the desktop app until Ctrl+C or the server stops. Returns the exit code."""
    paths = build_paths(short_name)
    existing = acquire_lock(paths)
    if existing is not None:
        if open_browser:
            held_token = None
            if not (paths.data_dir / SETUP_DONE_FILE).exists():
                try:
                    held_token = read_config(paths).get("setup_token")
                except LauncherError:
                    held_token = None
            webbrowser.open(setup_url(existing, held_token if isinstance(held_token, str) else None))
        return 0
    app: DesktopApp | None = None
    try:
        app = start_services(paths, edition, short_name, branding_file)
        update_lock(paths, app.port)
        if app.setup_token:
            print(f"Setup: {app.open_url}", flush=True)
        if open_browser:
            webbrowser.open(app.open_url)
        try:
            app.wait()
        except KeyboardInterrupt:
            pass
    finally:
        try:
            if app is not None:
                app.stop()
        finally:
            release_lock(paths)
    return 0
