"""Control of the bundled PostgreSQL server: initdb, start, wait, status, stop, create database."""

from __future__ import annotations

import os
import socket
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path
from urllib.parse import quote

from aegis.desktop.paths import AppPaths, LauncherError, ensure_data_dirs

SUPERUSER = "aegis_owner"
START_ACCESS_HINT = (
    "If this says Access is denied, the data folder may not be writable by your user account."
)
HOST = "127.0.0.1"
COMMAND_TIMEOUT = 60
START_TIMEOUT = 60
_LOG_TAIL_LINES = 20


def free_port() -> int:
    """Ask the OS for an unused TCP port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((HOST, 0))
        port: int = sock.getsockname()[1]
    return port


def log_tail(paths: AppPaths, lines: int = _LOG_TAIL_LINES) -> str:
    try:
        text = paths.pg_log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "(no PostgreSQL log yet)"
    return "\n".join(text.splitlines()[-lines:])


def _fail(paths: AppPaths, what: str, detail: str = "") -> LauncherError:
    message = f"PostgreSQL could not {what}."
    if detail.strip():
        message += f"\n{detail.strip()}"
    ctl_log = _pg_ctl_log(paths)
    if ctl_log.is_file():
        try:
            ctl_text = ctl_log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            ctl_text = ""
        message += f"\nEnd of {ctl_log}:\n" + "\n".join(ctl_text.splitlines()[-_LOG_TAIL_LINES:])
    message += f"\nEnd of {paths.pg_log}:\n{log_tail(paths)}"
    return LauncherError(message)


def _pg_ctl_log(paths: AppPaths) -> Path:
    """pg_ctl's own output file; never the file given to ``pg_ctl -l`` (the server's log)."""
    return paths.pg_log.parent / "pg_ctl.log"


def _creation_flags() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _run(paths: AppPaths, args: Sequence[str], what: str, timeout: int = COMMAND_TIMEOUT) -> str:
    try:
        done = subprocess.run(
            list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=_creation_flags(),
        )
    except FileNotFoundError as exc:
        detail = f"{args[0]} was not found. Check the PostgreSQL folder ({paths.pg_bin})."
        raise _fail(paths, what, detail) from exc
    except subprocess.TimeoutExpired as exc:
        raise _fail(paths, what, f"It took longer than {timeout} seconds.") from exc
    if done.returncode != 0:
        raise _fail(paths, what, done.stderr or done.stdout)
    return done.stdout


def initdb(paths: AppPaths, password: str) -> None:
    """Create a new data directory with SCRAM authentication and a UTF8 database."""
    ensure_data_dirs(paths)
    pwfile = paths.data_dir / "pg.pwfile"
    fd = os.open(pwfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(password + "\n")
    try:
        _run(
            paths,
            [
                paths.pg_tool("initdb"),
                "-D",
                str(paths.pgdata),
                "-U",
                SUPERUSER,
                "-A",
                "scram-sha-256",
                f"--pwfile={pwfile}",
                "-E",
                "UTF8",
                "--locale=C",
            ],
            "create the database folder",
            timeout=180,
        )
    finally:
        pwfile.unlink(missing_ok=True)


def status(paths: AppPaths) -> bool:
    """True if a server is running on this data directory (pg_ctl status)."""
    if not paths.pgdata.is_dir():
        return False
    try:
        done = subprocess.run(
            [paths.pg_tool("pg_ctl"), "status", "-D", str(paths.pgdata)],
            capture_output=True,
            text=True,
            timeout=COMMAND_TIMEOUT,
            check=False,
            creationflags=_creation_flags(),
        )
    except FileNotFoundError as exc:
        raise _fail(paths, "check its status", f"pg_ctl was not found in {paths.pg_bin}.") from exc
    except subprocess.TimeoutExpired as exc:
        raise _fail(paths, "check its status", "pg_ctl status timed out.") from exc
    return done.returncode == 0


def running_port(paths: AppPaths) -> int | None:
    """Port a running server listens on, read from postmaster.pid (4th line)."""
    try:
        lines = (paths.pgdata / "postmaster.pid").read_text(encoding="utf-8").splitlines()
        return int(lines[3])
    except (OSError, ValueError, IndexError):
        return None


def start(paths: AppPaths, port: int) -> None:
    """Start the server on 127.0.0.1:<port>, logging to the postgres log. Does not wait."""
    ensure_data_dirs(paths)
    args = [
        paths.pg_tool("pg_ctl"),
        "start",
        "-D",
        str(paths.pgdata),
        "-l",
        str(paths.pg_log),
        "-o",
        f"-p {port} -c listen_addresses={HOST}",
    ]
    # The server inherits the output handles, so point them at a file, not at pipes. It must not
    # be the -l file: on Windows the server could not open its own log while we hold it.
    try:
        with _pg_ctl_log(paths).open("ab") as log:
            done = subprocess.run(
                args,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                timeout=COMMAND_TIMEOUT,
                check=False,
                creationflags=_creation_flags(),
            )
    except FileNotFoundError as exc:
        raise _fail(paths, "start", f"pg_ctl was not found in {paths.pg_bin}.") from exc
    except subprocess.TimeoutExpired as exc:
        raise _fail(paths, "start", "pg_ctl start timed out.") from exc
    if done.returncode != 0:
        raise _fail(paths, "start", f"Data folder: {paths.data_dir}\n{START_ACCESS_HINT}")


def wait_ready(paths: AppPaths, port: int, timeout: float = START_TIMEOUT) -> None:
    """Block until pg_isready reports the server accepts connections."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            done = subprocess.run(
                [paths.pg_tool("pg_isready"), "-h", HOST, "-p", str(port)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
                creationflags=_creation_flags(),
            )
            if done.returncode == 0:
                return
        except FileNotFoundError as exc:
            raise _fail(paths, "be checked", f"pg_isready was not found in {paths.pg_bin}.") from exc
        except subprocess.TimeoutExpired:
            pass
        if time.monotonic() >= deadline:
            raise _fail(paths, "become ready", f"It did not answer within {timeout:.0f} seconds.")
        time.sleep(0.25)


def stop(paths: AppPaths, mode: str = "fast") -> None:
    """Stop the server (no error if it is not running)."""
    if not status(paths):
        return
    _run(paths, [paths.pg_tool("pg_ctl"), "stop", "-D", str(paths.pgdata), "-m", mode, "-w"], "stop")


def database_url(password: str, port: int, name: str, user: str = SUPERUSER) -> str:
    """SQLAlchemy URL (psycopg 3) for the local server."""
    return f"postgresql+psycopg://{quote(user, safe='')}:{quote(password, safe='')}@{HOST}:{port}/{name}"


def create_database(url: str, name: str) -> bool:
    """Create database ``name`` through the server in ``url`` if missing. True if it was created."""
    import psycopg
    from psycopg import sql

    conninfo = url.replace("postgresql+psycopg://", "postgresql://", 1)
    try:
        with psycopg.connect(conninfo, autocommit=True, connect_timeout=10) as connection:
            query = "SELECT 1 FROM pg_database WHERE datname = %s"
            if connection.execute(query, (name,)).fetchone() is not None:
                return False
            statement = sql.SQL("CREATE DATABASE {} ENCODING 'UTF8' TEMPLATE template0")
            connection.execute(statement.format(sql.Identifier(name)))
    except psycopg.Error as exc:
        raise LauncherError(f"Could not create the database {name!r}: {exc}") from exc
    return True
