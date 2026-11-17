"""Tests for the desktop launcher: paths, config, lock, and (with PostgreSQL 16) a full first run."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from aegis.desktop import launcher, postgres
from aegis.desktop import paths as desktop_paths
from aegis.desktop.paths import (
    DATA_DIR_ENV,
    PG_BIN_ENV,
    AppPaths,
    LauncherError,
    build_paths,
    read_config,
    write_config,
)


def _paths(tmp_path: Path, name: str = "TestApp") -> AppPaths:
    return build_paths(name, {DATA_DIR_ENV: str(tmp_path / name)})


def test_paths_from_override(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert paths.data_dir == tmp_path / "TestApp"
    assert paths.pgdata == paths.data_dir / "pgdata"
    assert paths.logs == paths.data_dir / "logs"
    assert paths.config_file == paths.data_dir / "config.json"


def test_paths_default_location_uses_short_name() -> None:
    env = {"LOCALAPPDATA": "C:/Local", "XDG_DATA_HOME": "/xdg"}
    paths = build_paths("Firm", env)
    base = Path(env["LOCALAPPDATA"] if os.name == "nt" else env["XDG_DATA_HOME"])
    assert paths.data_dir == base / "Firm"


def test_pg_bin_from_environment(tmp_path: Path) -> None:
    paths = build_paths("X", {DATA_DIR_ENV: str(tmp_path), PG_BIN_ENV: str(tmp_path / "pg")})
    assert paths.pg_bin == tmp_path / "pg"


def test_bad_short_name_rejected(tmp_path: Path) -> None:
    with pytest.raises(LauncherError):
        build_paths("a/b", {DATA_DIR_ENV: str(tmp_path)})


def test_config_round_trip(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert read_config(paths) == {}
    config = {
        "superuser_password": "pw",
        "secret_key": "key",
        "port": 1234,
        "edition": "demo",
        "app_name": "Aegis",
    }
    write_config(paths, config)
    assert read_config(paths) == config
    if os.name != "nt":
        assert paths.config_file.stat().st_mode & 0o077 == 0


def test_icacls_grant_on_simulated_windows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _paths(tmp_path)
    paths.data_dir.mkdir(parents=True)
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(desktop_paths.subprocess, "run", fake_run)
    monkeypatch.setattr(desktop_paths.os, "name", "nt")
    try:
        desktop_paths.grant_user_full_control(paths.data_dir, {"USERDOMAIN": "FIRM", "USERNAME": "alice"})
    finally:
        monkeypatch.undo()

    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ["icacls", str(paths.data_dir), "/grant", "FIRM\\alice:(OI)(CI)F", "/T", "/Q"]
    assert kwargs["timeout"] == 60
    assert "shell" not in kwargs or kwargs["shell"] is False


def test_icacls_missing_only_warns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(args[0])

    monkeypatch.setattr(desktop_paths.subprocess, "run", missing)
    monkeypatch.setattr(desktop_paths.os, "name", "nt")
    try:
        desktop_paths.grant_user_full_control(tmp_path, {"USERDOMAIN": "FIRM", "USERNAME": "alice"})
    finally:
        monkeypatch.undo()


@pytest.mark.skipif(os.name == "nt", reason="checks the non-Windows behaviour")
def test_no_icacls_elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(desktop_paths.subprocess, "run", fake_run)
    desktop_paths.ensure_data_dirs(_paths(tmp_path))
    assert calls == []


def test_bad_config_raises(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.data_dir.mkdir(parents=True)
    paths.config_file.write_text("not json", encoding="utf-8")
    with pytest.raises(LauncherError):
        read_config(paths)


def test_free_port_is_bindable() -> None:
    port = postgres.free_port()
    assert 1024 <= port <= 65535
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", port))


def test_settings_edition_mapping() -> None:
    assert launcher.settings_edition("demo") == "demo"
    assert launcher.settings_edition("live") == "production"
    with pytest.raises(LauncherError):
        launcher.settings_edition("other")


def test_single_instance_lock(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    assert launcher.acquire_lock(paths, wait=1) is None
    assert json.loads(paths.lock_file.read_text(encoding="utf-8"))["pid"] == os.getpid()
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        port = server.getsockname()[1]
        launcher.update_lock(paths, port)
        assert launcher.acquire_lock(paths, wait=1) == port
    launcher.release_lock(paths)
    assert not paths.lock_file.exists()


def test_stale_lock_is_replaced(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    paths.data_dir.mkdir(parents=True)
    paths.lock_file.write_text(json.dumps({"pid": 1, "port": postgres.free_port()}), encoding="utf-8")
    assert launcher.acquire_lock(paths, wait=1) is None
    launcher.release_lock(paths)


def _pg16_bin() -> Path | None:
    configured = os.environ.get(PG_BIN_ENV)
    if not configured:
        return None
    suffix = ".exe" if os.name == "nt" else ""
    postgres_exe = Path(configured) / f"postgres{suffix}"
    if not postgres_exe.is_file():
        return None
    out = subprocess.run([str(postgres_exe), "--version"], capture_output=True, text=True, check=False)
    return Path(configured) if " 16." in out.stdout else None


@pytest.mark.skipif(_pg16_bin() is None, reason="AEGIS_PG_BIN does not point at PostgreSQL 16 binaries")
def test_full_first_run_and_second_run(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    pg_bin = _pg16_bin()
    assert pg_bin is not None
    paths = build_paths("TestApp", {DATA_DIR_ENV: str(tmp_path / "TestApp"), PG_BIN_ENV: str(pg_bin)})

    first = launcher.start_services(paths, "demo", "TestApp")
    try:
        assert first.first_run
        with urllib.request.urlopen(f"{first.url}health", timeout=10) as response:
            body = json.loads(response.read())
        assert body["status"] == "ok"
        assert body["db"] == "ok"
        assert body["edition"] == "demo"
    finally:
        first.stop()
    assert not postgres.status(paths)
    password = read_config(paths)["superuser_password"]

    second = launcher.start_services(paths, "demo", "TestApp")
    try:
        assert not second.first_run
        assert read_config(paths)["superuser_password"] == password
        with urllib.request.urlopen(f"{second.url}health", timeout=10) as response:
            assert json.loads(response.read())["db"] == "ok"
    finally:
        second.stop()
    assert not postgres.status(paths)


def test_pg_ctl_start_output_not_the_server_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _paths(tmp_path)
    seen: dict[str, Any] = {}

    def fake_run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen["args"] = args
        seen["stdout"] = kwargs["stdout"].name
        seen["stderr"] = kwargs["stderr"].name
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(postgres.subprocess, "run", fake_run)
    postgres.start(paths, 5555)
    log_arg = seen["args"][seen["args"].index("-l") + 1]
    assert log_arg == str(paths.pg_log)
    assert Path(seen["stdout"]) == paths.logs / "pg_ctl.log"
    assert Path(seen["stderr"]) == paths.logs / "pg_ctl.log"
    assert Path(seen["stdout"]) != Path(log_arg)


def _clean_setup_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (launcher.SETUP_TOKEN_ENV, launcher.BRANDING_FILE_ENV, DATA_DIR_ENV):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


def test_first_run_config_has_setup_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    paths = _paths(tmp_path)
    monkeypatch.setattr(postgres, "initdb", lambda *_args, **_kwargs: None)
    paths.data_dir.mkdir(parents=True)
    (paths.data_dir / launcher.SETUP_DONE_FILE).write_text("", encoding="utf-8")
    config = launcher._first_run_setup(paths, "demo", "TestApp")
    assert len(config["setup_token"]) >= 40
    assert read_config(paths)["setup_token"] == config["setup_token"]
    assert not (paths.data_dir / launcher.SETUP_DONE_FILE).exists()


def test_prepare_setup_sets_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_setup_env(monkeypatch)
    paths = _paths(tmp_path)
    firm = tmp_path / "firm.json"
    firm.write_text("{}", encoding="utf-8")
    config: dict[str, Any] = {"setup_token": "tok123"}
    token = launcher.prepare_setup(paths, config, str(firm))
    assert token == "tok123"
    assert os.environ[launcher.SETUP_TOKEN_ENV] == "tok123"
    assert os.environ[DATA_DIR_ENV] == str(paths.data_dir)
    assert os.environ[launcher.BRANDING_FILE_ENV] == str(firm)
    app = launcher.DesktopApp(paths=paths, port=8123, pg_port=1, first_run=True, setup_token=token)
    assert app.open_url == "http://127.0.0.1:8123/setup/#tok123"


def test_prepare_setup_skips_missing_branding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_setup_env(monkeypatch)
    paths = _paths(tmp_path)
    launcher.prepare_setup(paths, {"setup_token": "t"}, str(tmp_path / "nope.json"))
    assert launcher.BRANDING_FILE_ENV not in os.environ


def test_setup_done_clears_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clean_setup_env(monkeypatch)
    paths = _paths(tmp_path)
    config: dict[str, Any] = {"secret_key": "k", "setup_token": "tok123"}
    desktop_paths.write_config(paths, config)
    (paths.data_dir / launcher.SETUP_DONE_FILE).write_text("", encoding="utf-8")
    token = launcher.prepare_setup(paths, config)
    assert token is None
    assert "setup_token" not in desktop_paths.read_config(paths)
    assert desktop_paths.read_config(paths)["secret_key"] == "k"
    assert not (paths.data_dir / launcher.SETUP_DONE_FILE).exists()
    assert launcher.SETUP_TOKEN_ENV not in os.environ
    app = launcher.DesktopApp(paths=paths, port=8123, pg_port=1, first_run=False)
    assert app.open_url == "http://127.0.0.1:8123/"


def test_setup_url_logged(tmp_path: Path) -> None:
    paths = _paths(tmp_path)
    launcher._log_setup_url(paths, "http://127.0.0.1:1/setup/#abc")
    text = (paths.logs / "launcher.log").read_text(encoding="utf-8")
    assert "Setup: http://127.0.0.1:1/setup/#abc" in text
